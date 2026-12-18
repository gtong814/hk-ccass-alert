import os
import re
import pandas as pd
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta

# ================= 設定區 =================
STOCK_CODE = os.getenv("STOCK_CODE", "06693")  # 5位港股代碼（唔洗 .HK）
CSV_PATH = "ccass_daily.csv"
PREV_CSV_PATH = "ccass_prev.csv"               # 用作計算「變動」
HISTORY_DIR = "history"                        # 歷史快照資料夾：history/YYYY-MM-DD.csv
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
    """將 YYYY/MM/DD 或 YYYY-MM-DD 轉成 YYYY-MM-DD，避免非法字元"""
    cleaned = re.sub(r"[^0-9]", "-", str(date_str).strip())
    parts = [p for p in cleaned.split("-") if p]
    if len(parts) == 3:
        return f"{parts[0].zfill(4)}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
    return datetime.now().strftime("%Y-%m-%d")


def fetch_hkex_ccass(stock_code, target_date_str):
    """抓取港交所 CCASS 繁體中文版指定日期的持股列表"""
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
        "txtShareholdingDate": target_date_str,  # YYYY/MM/DD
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


def main():
    df_new = pd.DataFrame()
    used_date = None
    today = datetime.now()

    for i in range(0, 8):
        dt = today - timedelta(days=i)
        if dt.weekday() >= 5:
            continue
        date_str = dt.strftime("%Y/%m/%d")
        print(f"嘗試抓取 {STOCK_CODE} @ {date_str} ...")
        try:
            df_try = fetch_hkex_ccass(STOCK_CODE, date_str)
        except Exception as e:
            print(f"  ⚠️ 請求失敗：{e}")
            continue
        if not df_try.empty:
            df_new = df_try
            used_date = date_str
            break

    if df_new.empty:
        raise RuntimeError(f"連續 7 個工作日均無法取得 {STOCK_CODE} 的 CCASS 資料")

    print(f"✅ 成功抓取 {STOCK_CODE} ({used_date})，共 {len(df_new)} 個席位")

    # 與上一日 CSV 對比，計算「變動」
    prev_map = {}
    if os.path.exists(CSV_PATH):
        try:
            df_prev = pd.read_csv(CSV_PATH, encoding="utf-8-sig")
            df_prev.to_csv(PREV_CSV_PATH, index=False, encoding="utf-8-sig")
            id_col = next((c for c in df_prev.columns if "編號" in c), None)
            hold_col = next((c for c in df_prev.columns if c == "持股"), None)
            if id_col and hold_col:
                for _, r in df_prev.iterrows():
                    prev_map[str(r[id_col]).strip()] = clean_int(r[hold_col])
        except Exception as e:
            print(f"⚠️ 讀取舊 CSV 失敗，變動將設為 0：{e}")

    df_new["變動"] = df_new.apply(
        lambda r: r["持股"] - prev_map.get(str(r["中央結算系統編號"]).strip(), 0)
        if prev_map
        else 0,
        axis=1,
    )

    cols = ["中央結算系統編號", "名稱", "持股", "變動", "持股%", "最後持股"]
    df_new = df_new[cols]

    # 儲存最新 CSV
    df_new.to_csv(CSV_PATH, index=False, encoding="utf-8-sig")
    print(f"💾 已儲存 {CSV_PATH}")

    # 按結算日期另存 history/YYYY-MM-DD.csv
    os.makedirs(HISTORY_DIR, exist_ok=True)
    snap_date = normalize_date_filename(used_date)
    history_path = os.path.join(HISTORY_DIR, f"ccass_{snap_date}.csv")
    df_new.to_csv(history_path, index=False, encoding="utf-8-sig")
    print(f"🗂️ 已另存歷史快照 {history_path}")


if __name__ == "__main__":
    main()
