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
    name = os.path.basename(path)
    m = re.search(r"(\d{4}-\d{2}-\d{2})", name)
    if m:
        return m.group(1)
    m2 = re.search(r"(\d{8})", name)
    if m2:
        d = m2.group(1)
        return f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    return ""


def load_snapshot(csv_path):
    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp950")

    df.columns = [c.replace("\n", "").replace(" ", "").strip() for c in df.columns]
    id_col = next((c for c in df.columns if "編號" in c), None)
    hold_col = next((c for c in df.columns if c == "持股"), None)
    if not id_col or not hold_col:
        return None

    df[id_col] = df[id_col].astype(str).str.strip()
    df["hold_num"] = df[hold_col].apply(clean_int)

    date_str = extract_date_from_path(csv_path)
    if not date_str and "最後持股" in df.columns:
        vals = df["最後持股"].dropna().astype(str).str.strip()
        if not vals.empty:
            date_str = vals.iloc[0][:10]

    return {
        "date": date_str,
        "north_hold": int(df[df[id_col].isin(NORTH_SEATS)]["hold_num"].sum()),
        "hsbc_hold": int(df[df[id_col] == HSBC_SEAT]["hold_num"].sum()),
    }


def build_stock_summary(code):
    files = sorted(glob.glob(os.path.join(HISTORY_DIR, code, "ccass_*.csv")))
    snaps = []
    for f in files:
        s = load_snapshot(f)
        if s and s["date"]:
            snaps.append(s)

    if not snaps:
        return None

    # 同一日保留最後一份快照，避免重複日期污染序列
    dedup = {}
    for s in sorted(snaps, key=lambda x: x["date"]):
        dedup[s["date"]] = s
    snaps = [dedup[k] for k in sorted(dedup.keys())]

    series = []
    for i, s in enumerate(snaps):
        if i == 0:
            north_flow = 0
            hsbc_flow = 0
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

    return {
        "code": code,
        "snapshots": len(series),
        "latest_date": series[-1]["date"],
        "north_5d": int(sum(x["north_flow"] for x in series[-5:])),
        "north_20d": int(sum(x["north_flow"] for x in series[-20:])),
        "hsbc_5d": int(sum(x["hsbc_flow"] for x in series[-5:])),
        "hsbc_20d": int(sum(x["hsbc_flow"] for x in series[-20:])),
        "series": series[-30:],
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
    print(f"已產生 {OUT_PATH}（共 {len(summary)} 隻股票）")


if __name__ == "__main__":
    main()
