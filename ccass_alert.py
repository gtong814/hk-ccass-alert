import os
import re
import pandas as pd
from datetime import datetime, timezone, timedelta

# ================= 設定區 =================
STOCK_CODE = os.getenv("STOCK_CODE", "06693.HK")
if STOCK_CODE.isdigit() and len(STOCK_CODE) == 5:
    STOCK_CODE = f"{STOCK_CODE}.HK"

CSV_PATH = "ccass_daily.csv"
REPORT_PATH = "latest_report.md"

SEATS = {
    "CICC": "B01654",             # 中國國際金融香港證券
    "HSBC": "C00019",             # 香港上海匯豐銀行
    "MLFE": "B01224",             # MLFE LTD (美林)
    "SH_CONNECT": "A00004",       # 中證登 (滬港通)
    "SZ_CONNECT": "A00003",       # 中證登 (深港通)
}

RETAIL_SEATS = ["B01955", "B02142", "B02195", "B01345"]

TH_CICC_WARN = 1_000_000
TH_CICC_RED = 5_000_000
TH_HSBC_RED = 2_000_000
TH_MLFE_WARN = 500_000
TH_NORTH_WARN = 1_500_000
TH_NORTH_RED = 4_000_000
TH_RETAIL_SURGE = 300_000
# ==========================================


def clean_num(val):
    if pd.isna(val):
        return 0
    s = str(val).replace(",", "").strip()
    if s == "" or s == "-":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def strip_html_tags(text):
    return re.sub(r"<[^>]+>", "", text)


def analyze_ccass(csv_path):
    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp950")

    df.columns = [c.replace("\n", "").replace(" ", "").strip() for c in df.columns]

    id_col = next((c for c in df.columns if "編號" in c), None)
    chg_col = next((c for c in df.columns if "變動" in c and "具名" not in c), None)
    hold_col = next((c for c in df.columns if c == "持股"), None)
    date_col = next((c for c in df.columns if "最後持股" in c), None)

    if not all([id_col, chg_col, hold_col]):
        raise ValueError(f"找不到必要欄位，目前 CSV 欄位為：{list(df.columns)}")

    df[id_col] = df[id_col].astype(str).str.strip()
    df["hold_num"] = df[hold_col].apply(clean_num)
    df["chg_num"] = df[chg_col].apply(clean_num) if chg_col else 0

    def get_seat(code):
        row = df[df[id_col] == code]
        if row.empty:
            return 0, 0, "N/A"
        r = row.iloc[0]
        last_dt = str(r[date_col]).strip() if date_col else "N/A"
        return int(r["hold_num"]), int(r["chg_num"]), last_dt

    cicc_h, cicc_d, cicc_dt = get_seat(SEATS["CICC"])
    hsbc_h, hsbc_d, hsbc_dt = get_seat(SEATS["HSBC"])
    mlfe_h, mlfe_d, mlfe_dt = get_seat(SEATS["MLFE"])
    sh_h, sh_d, sh_dt = get_seat(SEATS["SH_CONNECT"])
    sz_h, sz_d, sz_dt = get_seat(SEATS["SZ_CONNECT"])

    north_hold = sh_h + sz_h
    north_chg = sh_d + sz_d

    retail_df = df[df[id_col].isin(RETAIL_SEATS)]
    retail_chg = int(retail_df["chg_num"].sum())

    alerts = []
    if abs(cicc_d) >= TH_CICC_RED:
        alerts.append(f"- 🔴 **中金異動紅燈**：變動 {cicc_d:+,} 股（疑大額轉倉或派發）")
    elif abs(cicc_d) >= TH_CICC_WARN:
        alerts.append(f"- 🟡 **中金異動黃燈**：變動 {cicc_d:+,} 股")

    if hsbc_d <= -TH_HSBC_RED:
        alerts.append(f"- 🔴 **匯豐大額減持**：{hsbc_d:+,} 股（托底鬆動）")

    if north_chg <= -TH_NORTH_RED:
        alerts.append(f"- 🔴 **北水單日急撤**：合計 {north_chg:+,} 股")
    elif north_chg <= -TH_NORTH_WARN and hsbc_d <= 0:
        alerts.append(f"- 🟡 **流動性共振警戒**：北水 {north_chg:+,} 且匯豐無增持")

    if mlfe_d <= -TH_MLFE_WARN and retail_chg >= TH_RETAIL_SURGE:
        alerts.append(f"- 🔴 **外資轉手散戶**：美林 {mlfe_d:+,} / 散戶 {retail_chg:+,}")

    dates = {cicc_dt, hsbc_dt, mlfe_dt, sh_dt, sz_dt} - {"N/A", "nan", ""}
    if len(dates) > 1:
        alerts.append(f"- ⚠️ **結算日期未對齊**：{', '.join(sorted(dates))}，留意跨日時差")

    hkt_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT")
    status = "🚨 CCASS 風險警報" if alerts else "✅ CCASS 每日監控（無紅黃燈）"

    lines = [
        f"## {status} | `{STOCK_CODE}`",
        f"更新時間：{hkt_now}",
        "",
        "| 監控對象 | 持股 | 變動 | 最後持股日 |",
        "| :--- | ---: | ---: | :--- |",
        f"| **中金 (B01654)** | {cicc_h:,} | {cicc_d:+,} | {cicc_dt} |",
        f"| **匯豐 (C00019)** | {hsbc_h:,} | {hsbc_d:+,} | {hsbc_dt} |",
        f"| **美林 (B01224)** | {mlfe_h:,} | {mlfe_d:+,} | {mlfe_dt} |",
        f"| **北水合計** | {north_hold:,} | {north_chg:+,} | — |",
        f"| └ 滬 (A00004) | {sh_h:,} | {sh_d:+,} | {sh_dt} |",
        f"| └ 深 (A00003) | {sz_h:,} | {sz_d:+,} | {sz_dt} |",
        f"| **零售代表** (富途/老虎/長橋/輝立) | — | {retail_chg:+,} | — |",
    ]

    if alerts:
        lines.extend(["", "### 觸發警報"] + [strip_html_tags(a) for a in alerts])

    return "\n".join(lines)


if __name__ == "__main__":
    report = analyze_ccass(CSV_PATH)
    print(report)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(report + "\n")
