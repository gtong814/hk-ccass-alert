import pandas as pd
import requests
import os
from datetime import datetime

# ================= 設定區 =================
STOCK_CODE = "06693.HK"           # 可自行更改股票代碼
CSV_PATH = "ccass_daily.csv"      # 今日 CCASS CSV 檔案路徑

# Telegram Bot 設定（建議填入環境變數或直接貼上）
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "你的_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "你的_CHAT_ID")

# 監控席位編號
SEATS = {
    "CICC": "B01654",             # 中國國際金融香港證券
    "HSBC": "C00019",             # 香港上海匯豐銀行
    "MLFE": "B01224",             # MLFE LTD (美林)
    "SH_CONNECT": "A00004",       # 中證登 (滬港通)
    "SZ_CONNECT": "A00003",       # 中證登 (深港通)
}

# 零售代表券商（富途、老虎、長橋、輝立）
RETAIL_SEATS = ["B01955", "B02142", "B02195", "B01345"]

# 警報門檻（股數）
TH_CICC_WARN = 1_000_000          # 中金黃燈
TH_CICC_RED = 5_000_000           # 中金紅燈
TH_HSBC_RED = 2_000_000           # 匯豐單日大減
TH_MLFE_WARN = 500_000            # 美林反向減持
TH_NORTH_WARN = 1_500_000         # 北水單日淨流出黃燈
TH_NORTH_RED = 4_000_000          # 北水單日淨流出紅燈
TH_RETAIL_SURGE = 300_000         # 散戶逆勢接貨門檻
# ==========================================


def clean_num(val):
    """將帶逗號的字串轉為整數"""
    if pd.isna(val):
        return 0
    s = str(val).replace(",", "").strip()
    if s == "" or s == "-":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def send_telegram(message):
    """發送 HTML 格式的 Telegram 訊息"""
    if "你的_" in TELEGRAM_BOT_TOKEN or "你的_" in TELEGRAM_CHAT_ID:
        print("⚠️ 尚未設定 TELEGRAM_BOT_TOKEN 或 CHAT_ID，僅於終端機輸出：\n")
        print(message)
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=15)
    if resp.status_code == 200:
        print("✅ Telegram 訊息已成功發送")
    else:
        print(f"❌ 發送失敗 ({resp.status_code}): {resp.text}")


def analyze_ccass(csv_path):
    # 讀取 CSV（自動兼容 utf-8-sig 與 big5/cp950）
    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp950")

    # 清理欄位名稱中的換行與多餘空白
    df.columns = [c.replace("\n", "").replace(" ", "").strip() for c in df.columns]

    # 對應欄位名稱（支援你貼上的 CCASS 表格格式）
    id_col = next((c for c in df.columns if "編號" in c), None)
    chg_col = next((c for c in df.columns if "變動" in c and "具名" not in c), None)
    hold_col = next((c for c in df.columns if c == "持股"), None)
    date_col = next((c for c in df.columns if "最後持股" in c), None)

    if not all([id_col, chg_col, hold_col]):
        raise ValueError(f"找不到必要欄位，目前 CSV 欄位為：{list(df.columns)}")

    df[id_col] = df[id_col].astype(str).str.strip()
    df["hold_num"] = df[hold_col].apply(clean_num)
    df["chg_num"] = df[chg_col].apply(clean_num)

    def get_seat(code):
        row = df[df[id_col] == code]
        if row.empty:
            return 0, 0, "N/A"
        r = row.iloc[0]
        last_dt = str(r[date_col]).strip() if date_col else "N/A"
        return int(r["hold_num"]), int(r["chg_num"]), last_dt

    # 擷取核心席位數據
    cicc_h, cicc_d, cicc_dt = get_seat(SEATS["CICC"])
    hsbc_h, hsbc_d, hsbc_dt = get_seat(SEATS["HSBC"])
    mlfe_h, mlfe_d, mlfe_dt = get_seat(SEATS["MLFE"])
    sh_h, sh_d, sh_dt = get_seat(SEATS["SH_CONNECT"])
    sz_h, sz_d, sz_dt = get_seat(SEATS["SZ_CONNECT"])

    north_hold = sh_h + sz_h
    north_chg = sh_d + sz_d

    # 計算零售代表券商合計
    retail_df = df[df[id_col].isin(RETAIL_SEATS)]
    retail_chg = int(retail_df["chg_num"].sum())

    # 判斷警報條件
    alerts = []

    if abs(cicc_d) >= TH_CICC_RED:
        alerts.append(f"🔴 <b>中金異動紅燈</b>：變動 {cicc_d:+,} 股（疑大額轉倉或派發）")
    elif abs(cicc_d) >= TH_CICC_WARN:
        alerts.append(f"🟡 <b>中金異動黃燈</b>：變動 {cicc_d:+,} 股")

    if hsbc_d <= -TH_HSBC_RED:
        alerts.append(f"🔴 <b>匯豐大額減持</b>：{hsbc_d:+,} 股（托底鬆動）")

    if north_chg <= -TH_NORTH_RED:
        alerts.append(f"🔴 <b>北水單日急撤</b>：合計 {north_chg:+,} 股")
    elif north_chg <= -TH_NORTH_WARN and hsbc_d <= 0:
        alerts.append(f"🟡 <b>流動性共振警戒</b>：北水 {north_chg:+,} 且匯豐無增持")

    if mlfe_d <= -TH_MLFE_WARN and retail_chg >= TH_RETAIL_SURGE:
        alerts.append(f"🔴 <b>外資轉手散戶</b>：美林 {mlfe_d:+,} / 散戶 {retail_chg:+,}")

    # T+2 結算日期未對齊提醒
    dates = {cicc_dt, hsbc_dt, mlfe_dt, sh_dt, sz_dt} - {"N/A", "nan"}
    if len(dates) > 1:
        alerts.append(f"⚠️ <b>結算日期未對齊</b>：{', '.join(sorted(dates))}，留意跨日時差")

    # 組合 Telegram 報告
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    status_header = "🚨 <b>CCASS 風險警報</b>" if alerts else "✅ <b>CCASS 每日監控（無紅黃燈）</b>"

    lines = [
        f"{status_header} | <code>{STOCK_CODE}</code>",
        f"時間：{now_str}",
        "────────────────",
        f"• <b>中金 (B01654)</b>：{cicc_h:,} ({cicc_d:+,}) [{cicc_dt}]",
        f"• <b>匯豐 (C00019)</b>：{hsbc_h:,} ({hsbc_d:+,}) [{hsbc_dt}]",
        f"• <b>美林 (B01224)</b>：{mlfe_h:,} ({mlfe_d:+,}) [{mlfe_dt}]",
        f"• <b>北水合計</b>：{north_hold:,} ({north_chg:+,})",
        f"  └ 滬(A00004): {sh_d:+,} | 深(A00003): {sz_d:+,}",
        f"• <b>零售代表</b>（富途/老虎/長橋/輝立）：{retail_chg:+,}",
    ]

    if alerts:
        lines.append("────────────────")
        lines.append("<b>觸發警報：</b>")
        lines.extend(alerts)

    return "\n".join(lines)


if __name__ == "__main__":
    report = analyze_ccass(CSV_PATH)
    send_telegram(report)
