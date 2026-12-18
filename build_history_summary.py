import os
import re
import json
import glob
import pandas as pd
from datetime import datetime, timezone, timedelta

DATA_DIR = "data"
HISTORY_DIR = "history"
OUT_PATH = os.path.join(DATA_DIR, "history_summary.json")

NORTH_SEATS = ["A00003", "A00004"]
HSBC_SEAT = "C00019"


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


def extract_date_from_path(path):
    m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(path))
    return m.group(1) if m else ""


def load_snapshot(csv_path):
    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp950")

    df.columns = [c.replace("\n", "").replace(" ", "").strip() for c in df.columns]
    id_col = next((c for c in df.columns if "編號" in c), None)
    hold_col = next((c for c in df.columns if c == "持股"), None)
    chg_col = next((c for c in df.columns if "變動" in c and "具名" not in c), None)
    if not id_col or not hold_col:
        return None

    df[id_col] = df[id_col].astype(str).str.strip()
    df["hold_num"] = df[hold_col].apply(clean_int)
    df["chg_num"] = df[chg_col].apply(clean_num) if chg_col else 0

    north_hold = int(df[df[id_col].isin(NORTH_SEATS)]["hold_num"].sum())
    hsbc_hold = int(df[df[id_col] == HSBC_SEAT]["hold_num"].sum())

    north_chg_csv = int(df[df[id_col].isin(NORTH_SEATS)]["chg_num"].sum())
    hsbc_chg_csv = int(df[df[id_col] == HSBC_SEAT]["chg_num"].sum())

    return {
        "date": extract_date_from_path(csv_path),
        "north_hold": north_hold,
        "hsbc_hold": hsbc_hold,
        "north_chg_csv": north_chg_csv,
        "hsbc_chg_csv": hsbc_chg_csv,
    }


def build_stock_summary(code):
    files = sorted(glob.glob(os.path.join(HISTORY_DIR, code, "ccass_*.csv")))
    snaps = []
    for f in files:
        s = load_snapshot(f)
        if s and s["date"]:
            snaps.append(s)

    snaps.sort(key=lambda x: x["date"])
    if not snaps:
        return None

    # 計算每日淨流：優先用相鄰快照持股差；若只有 1 筆則退回 CSV 變動欄
    series = []
    for i, s in enumerate(snaps):
        if i == 0:
            north_flow = s["north_chg_csv"]
            hsbc_flow = s["hsbc_chg_csv"]
        else:
            prev = snaps[i - 1]
            north_flow = s["north_hold"] - prev["north_hold"]
            hsbc_flow = s["hsbc_hold"] - prev["hsbc_hold"]

        series.append({
            "date": s["date"],
            "north_hold": s["north_hold"],
            "hsbc_hold": s["hsbc_hold"],
            "north_flow": int(north_flow),
            "hsbc_flow": int(hsbc_flow),
        })

    def sum_last(key, n):
        return int(sum(x[key] for x in series[-n:]))

    return {
        "code": code,
        "snapshots": len(series),
        "latest_date": series[-1]["date"],
        "north_5d": sum_last("north_flow", 5),
        "north_20d": sum_last("north_flow", 20),
        "hsbc_5d": sum_last("hsbc_flow", 5),
        "hsbc_20d": sum_last("hsbc_flow", 20),
        "series": series[-30:],  # 保留最近 30 日方便日後擴充圖表
    }


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    stock_dirs = sorted(
        d for d in os.listdir(HISTORY_DIR)
        if os.path.isdir(os.path.join(HISTORY_DIR, d))
    ) if os.path.exists(HISTORY_DIR) else []

    summary = {}
    for code in stock_dirs:
        info = build_stock_summary(code)
        if info:
            summary[code] = info

    payload = {
        "updated_hkt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT"),
        "stocks": summary,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"📊 已產生 {OUT_PATH}（共 {len(summary)} 隻股票）")


if __name__ == "__main__":
    main()
