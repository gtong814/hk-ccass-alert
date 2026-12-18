import os
import re
import pandas as pd
from datetime import datetime, timezone, timedelta

# ================= 設定區 =================
STOCK_CODES_ENV = os.getenv("STOCK_CODES", os.getenv("STOCK_CODE", "06693,01177,00697"))
STOCK_CODES = [c.strip().replace(".HK", "").zfill(5) for c in STOCK_CODES_ENV.split(",") if c.strip()]
DATA_DIR = "data"

SEATS = {
    "CICC": "B01654",
    "HSBC": "C00019",
    "MLFE": "B01224",
    "SH_CONNECT": "A00004",
    "SZ_CONNECT": "A00003",
}
RETAIL_SEATS = ["B01955", "B02142", "B02195", "B01345"]

TH_CICC_WARN = 1_000_000
TH_CICC_RED = 5_000_000
TH_HSBC_RED = 2_000_000
TH_MLFE_WARN = 500_000
TH_NORTH_WARN = 1_500_000
TH_NORTH_RED = 4_000_000
TH_RETAIL_SURGE = 300_000
TH_TRANSFER_MIN = 1_000_000       # 轉倉對稱偵測門檻（股數）
TH_CORNERSTONE_DROP = 20_000_000  # 基石級別大額減持門檻（股數）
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


def analyze_one(code):
    csv_path = os.path.join(DATA_DIR, f"{code}_daily.csv")
    if not os.path.exists(csv_path):
        print(f"⚠️ 找不到 {csv_path}，跳過")
        return

    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp950")

    df.columns = [c.replace("\n", "").replace(" ", "").strip() for c in df.columns]
    id_col = next((c for c in df.columns if "編號" in c), None)
    chg_col = next((c for c in df.columns if "變動" in c and "具名" not in c), None)
    hold_col = next((c for c in df.columns if c == "持股"), None)
    date_col = next((c for c in df.columns if "最後持股" in c), None)

    df[id_col] = df[id_col].astype(str).str.strip()
    df["hold_num"] = df[hold_col].apply(clean_num)
    df["chg_num"] = df[chg_col].apply(clean_num) if chg_col else 0

    def get_seat(seat_code):
        row = df[df[id_col] == seat_code]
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
    retail_hold = int(retail_df["hold_num"].sum())
    retail_chg = int(retail_df["chg_num"].sum())

    max_in_row = df.loc[df["chg_num"].idxmax()] if not df.empty else None
    max_out_row = df.loc[df["chg_num"].idxmin()] if not df.empty else None

    alerts = []
    if abs(cicc_d) >= TH_CICC_RED:
        alerts.append(f"- 🔴 **中金異動紅燈**：變動 {cicc_d:+,} 股")
    elif abs(cicc_d) >= TH_CICC_WARN:
        alerts.append(f"- 🟡 **中金異動黃燈**：變動 {cicc_d:+,} 股")
    if hsbc_d <= -TH_HSBC_RED:
        alerts.append(f"- 🔴 **匯豐大額減持**：{hsbc_d:+,} 股")
    if north_chg <= -TH_NORTH_RED:
        alerts.append(f"- 🔴 **北水單日急撤**：合計 {north_chg:+,} 股")
    elif north_chg <= -TH_NORTH_WARN and hsbc_d <= 0:
        alerts.append(f"- 🟡 **流動性共振警戒**：北水 {north_chg:+,} 且匯豐無增持")
    if mlfe_d <= -TH_MLFE_WARN and retail_chg >= TH_RETAIL_SURGE:
        alerts.append(f"- 🔴 **外資轉手散戶**：美林 {mlfe_d:+,} / 散戶 {retail_chg:+,}")

    # 自動偵測疑似大手轉倉、派發、以及基石級別（2,000 萬股+）異常減持
    if max_in_row is not None and max_out_row is not None:
        max_in = int(max_in_row["chg_num"])
        max_out = int(max_out_row["chg_num"])
        in_label = f"{max_in_row[id_col]}"
        out_label = f"{max_out_row[id_col]}"

        if max_in >= TH_TRANSFER_MIN and abs(max_out) >= TH_TRANSFER_MIN:
            ratio = abs(max_in - abs(max_out)) / max(max_in, abs(max_out))
            if ratio <= 0.20:
                alerts.append(
                    f"- 🔄 **疑似大手轉倉**：{out_label} ({max_out:+,}) ↔ {in_label} ({max_in:+,})，請對照 T-2 成交量確認"
                )
            elif max_out <= -TH_CORNERSTONE_DROP:
                alerts.append(
                    f"- 🔴 **基石/主控級別大額減持**：{out_label} ({max_out:+,})，無對稱接貨，請即查權益披露 (DI)"
                )
            elif retail_chg >= TH_RETAIL_SURGE:
                alerts.append(
                    f"- 🟡 **疑似大戶派發**：最大減持 {out_label} ({max_out:+,})，同時零售代表淨增 {retail_chg:+,}"
                )
        elif max_out <= -TH_CORNERSTONE_DROP:
            alerts.append(
                f"- 🔴 **基石/主控級別大額減持**：{out_label} ({max_out:+,})，無對稱接貨，請即查權益披露 (DI)"
            )

    dates = {cicc_dt, hsbc_dt, mlfe_dt, sh_dt, sz_dt} - {"N/A", "nan", ""}
    if len(dates) > 1:
        alerts.append(f"- ⚠️ **結算日期未對齊**：{', '.join(sorted(dates))}")

    hkt_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT")
    status = "🚨 CCASS 風險警報" if alerts else "✅ CCASS 每日監控（無紅黃燈）"

    lines = [
        f"## {status} | `{code}.HK`",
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
        f"| **零售代表** (富途/老虎/長橋/輝立) | {retail_hold:,} | {retail_chg:+,} | — |",
    ]
    if alerts:
        lines.extend(["", "### 觸發警報"] + [strip_html_tags(a) for a in alerts])

    report = "\n".join(lines) + "\n"
    report_path = os.path.join(DATA_DIR, f"{code}_report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)

    if code == STOCK_CODES[0]:
        with open("latest_report.md", "w", encoding="utf-8") as f:
            f.write(report)

    print(f"📄 已產生 {report_path} ({'有警報' if alerts else '正常'})")


def main():
    for code in STOCK_CODES:
        analyze_one(code)


if __name__ == "__main__":
    main()
