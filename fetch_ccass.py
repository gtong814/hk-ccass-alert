import os
import re
import json
import time
import pandas as pd
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta, timezone

# ================= 設定區 =================
STOCK_CODES_ENV = os.getenv("STOCK_CODES", os.getenv("STOCK_CODE", "06693,01177,00697"))
STOCK_CODES = [c.strip().replace(".HK", "").zfill(5) for c in STOCK_CODES_ENV.split(",") if c.strip()]

DATA_DIR = "data"
HISTORY_DIR = "history"
MANIFEST_PATH = os.path.join(DATA_DIR, "manifest.json")
# ==========================================

URL = "https://www3.hkexnews.hk/sdw/search/searchsdw_c.aspx"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Referer": URL,
}


def clean_int(val):
    if val is None or pd.isna(val):
        return 0
    s = str(val).replace(",", "").strip()
    if not s or s == "-":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def normalize_date_filename(date_str):
    cleaned = re.sub(r"[^0-9]", "-", str(date_str).strip())
    parts = [p for p in cleaned.split("-") if p]
    if len(parts) == 3:
        return f"{parts[0].zfill(4)}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
    return datetime.now().strftime("%Y-%m-%d")


def fetch_hkex_ccass(stock_code, target_date_str):
    session = requests.Session()
    r1 = session.get(URL, headers=HEADERS, timeout=30)
    r1.raise_for_status()
    soup1 = BeautifulSoup(r1.text, "html.parser")

    def get_val(name):
        el = soup1.find("input", {"name": name})
        return el.get("value", "") if el else ""

    payload = {
        "__EVENTTARGET": "btnSearch",
        "__EVENTARGUMENT": "",
        "__VIEWSTATE": get_val("__VIEWSTATE"),
        "__VIEWSTATEGENERATOR": get_val("__VIEWSTATEGENERATOR"),
        "__EVENTVALIDATION": get_val("__EVENTVALIDATION"),
        "today": get_val("today"),
        "sortBy": "shareholding",
        "sortDirection": "desc",
        "alertMsg": "",
        "txtShareholdingDate": target_date_str,
        "txtStockCode": stock_code,
        "txtStockName": "",
        "txtParticipantID": "",
        "txtParticipantName": "",
        "txtSelPartID": "",
    }

    r2 = session.post(URL, data=payload, headers=HEADERS, timeout=30)
    r2.raise_for_status()
    soup2 = BeautifulSoup(r2.text, "html.parser")

    table = soup2.find("table", class_="table-scroll")
    if not table:
        return pd.DataFrame()

    rows = []
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td")
        if len(tds) < 4:
            continue

        def cell_text(td):
            div = td.find("div", class_="mobile-list-body")
            return (div.get_text(strip=True) if div else td.get_text(strip=True)).strip()

        part_id = cell_text(tds[0])
        part_name = cell_text(tds[1])
        shareholding = clean_int(cell_text(tds[3]))
        pct_raw = cell_text(tds[4]).replace("%", "").strip() if len(tds) > 4 else ""

        if not part_id:
            continue

        rows.append(
            {
                "中央結算系統編號": part_id,
                "名稱": part_name,
                "持股": shareholding,
                "持股%": pct_raw,
                "最後持股": target_date_str.replace("/", "-"),
            }
        )

    return pd.DataFrame(rows)


def process_one_stock(code):
    df_new = pd.DataFrame()
    used_date = None
    today = datetime.now()

    for i in range(0, 8):
        dt = today - timedelta(days=i)
        if dt.weekday() >= 5:
            continue
        date_str = dt.strftime("%Y/%m/%d")
        print(f"[{code}] 嘗試抓取 {date_str} ...")
        try:
            df_try = fetch_hkex_ccass(code, date_str)
        except Exception as e:
            print(f"  [{code}] ⚠️ 請求失敗：{e}")
            continue
        if not df_try.empty:
            df_new = df_try
            used_date = date_str
            break

    if df_new.empty:
        print(f"❌ [{code}] 連續 7 個工作日均無法取得 CCASS 資料，跳過")
        return None

    csv_path = os.path.join(DATA_DIR, f"{code}_daily.csv")
    prev_path = os.path.join(DATA_DIR, f"{code}_prev.csv")

    prev_map = {}
    if os.path.exists(csv_path):
        try:
            df_prev = pd.read_csv(csv_path, encoding="utf-8-sig")
            df_prev.to_csv(prev_path, index=False, encoding="utf-8-sig")
            id_col = next((c for c in df_prev.columns if "編號" in c), None)
            hold_col = next((c for c in df_prev.columns if c == "持股"), None)
            if id_col and hold_col:
                for _, r in df_prev.iterrows():
                    prev_map[str(r[id_col]).strip()] = clean_int(r[hold_col])
        except Exception as e:
            print(f"⚠️ [{code}] 讀取舊 CSV 失敗：{e}")

    df_new["變動"] = df_new.apply(
        lambda r: r["持股"] - prev_map.get(str(r["中央結算系統編號"]).strip(), 0)
        if prev_map
        else 0,
        axis=1,
    )

    cols = ["中央結算系統編號", "名稱", "持股", "變動", "持股%", "最後持股"]
    df_new = df_new[cols]

    os.makedirs(DATA_DIR, exist_ok=True)
    df_new.to_csv(csv_path, index=False, encoding="utf-8-sig")

    snap_date = normalize_date_filename(used_date)
    stock_hist_dir = os.path.join(HISTORY_DIR, code)
    os.makedirs(stock_hist_dir, exist_ok=True)
    hist_path = os.path.join(stock_hist_dir, f"ccass_{snap_date}.csv")
    df_new.to_csv(hist_path, index=False, encoding="utf-8-sig")

    # 向下相容：第一隻股票亦同步寫一份根目錄 ccass_daily.csv
    if code == STOCK_CODES[0]:
        df_new.to_csv("ccass_daily.csv", index=False, encoding="utf-8-sig")

    print(f"✅ [{code}] 完成 ({snap_date})，{len(df_new)} 席位 -> {csv_path}")
    return {"code": code, "date": snap_date, "seats": len(df_new)}


def main():
    results = []
    for idx, code in enumerate(STOCK_CODES):
        res = process_one_stock(code)
        if res:
            results.append(res)
        if idx < len(STOCK_CODES) - 1:
            time.sleep(1.5)

    if not results:
        raise RuntimeError("所有股票均無法取得 CCASS 資料")

    os.makedirs(DATA_DIR, exist_ok=True)
    manifest = {
        "updated_hkt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT"),
        "stocks": results,
    }
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"📝 已更新 {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
