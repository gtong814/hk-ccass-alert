from pathlib import Path
from urllib.error import HTTPError, URLError
import glob
import json
import os
import numpy as np
import pandas as pd
import yfinance as yf

# ==========================================
# 1. 設定區（可由 GitHub Actions env 覆寫）
# ==========================================
DATA_SOURCE = os.getenv("DATA_SOURCE", "auto").strip().lower()  # "auto" | "github" | "local"
STOCK_CODE = os.getenv("STOCK_CODE", "06693").strip().zfill(5)
YF_TICKER = os.getenv("YF_TICKER", "6693.HK").strip()
GOLD_TICKER = "GLD"
COST = 0.003  # 港股來回交易成本估算約 0.3%

GITHUB_RAW_URL = os.getenv(
    "GITHUB_RAW_URL",
    f"https://raw.githubusercontent.com/gtong814/hk-ccass-alert/main/data/{STOCK_CODE}_daily.csv",
).strip()

CSV_PATH = os.getenv("CSV_PATH", f"data/{STOCK_CODE}_daily.csv").strip()
HISTORY_CSV_PATH = os.getenv("HISTORY_CSV_PATH", f"data/ccass_history_{STOCK_CODE}.csv").strip()
SUMMARY_JSON_PATH = os.getenv("SUMMARY_JSON_PATH", f"data/winrate_summary_{STOCK_CODE}.json").strip()
CACHE_LOCAL_ON_FETCH = True


# ==========================================
# 2. 網址正規化與資料載入
# ==========================================
def normalize_github_raw_url(url: str) -> str:
    url = (url or "").strip()
    if "github.com/" in url and "/blob/" in url:
        return (
            url.replace("https://github.com/", "https://raw.githubusercontent.com/")
            .replace("/blob/", "/")
        )
    return url


def print_missing_hints(csv_path: str, raw_url: str, network_err: str | None = None):
    cwd = os.getcwd()
    found_csvs = sorted(glob.glob("**/*.csv", recursive=True))[:20]

    print("\n❌ 無法載入 CCASS CSV，請檢查以下項目：")
    print(f"  1. 目前工作目錄：{cwd}")
    print(f"  2. 本地目標路徑：{Path(csv_path).resolve()}（存在：{Path(csv_path).exists()}）")
    print(f"  3. GitHub Raw 網址：{raw_url or '（未設定）'}")
    if network_err:
        print(f"  4. 遠端讀取錯誤：{network_err}")
    if found_csvs:
        print("  5. 目前目錄下偵測到的 CSV 檔案：")
        for p in found_csvs:
            print(f"     - {p}")
    else:
        print("  5. 目前目錄下沒有找到任何 .csv 檔案。")


def load_raw_csv_with_fallback(
    data_source: str,
    raw_url: str,
    local_path: str,
    cache_local: bool = True,
) -> tuple[pd.DataFrame, str]:
    normalized_url = normalize_github_raw_url(raw_url)
    network_err = None

    if data_source in ("auto", "github") and normalized_url:
        try:
            print(f"正在從 GitHub 讀取 CSV：{normalized_url}")
            raw = pd.read_csv(normalized_url)
            if cache_local and local_path:
                out_path = Path(local_path)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                raw.to_csv(out_path, index=False)
                print(f"已同步快取至本地：{out_path}")
            return raw, f"github:{normalized_url}"
        except (HTTPError, URLError, ValueError, Exception) as exc:
            network_err = f"{type(exc).__name__}: {exc}"
            if data_source == "github":
                print_missing_hints(local_path, normalized_url, network_err)
                raise FileNotFoundError(f"GitHub CSV 讀取失敗：{normalized_url}") from exc
            print(f"⚠️ GitHub 讀取失敗（{network_err}），改嘗試本地檔案：{local_path}")

    if data_source in ("auto", "local"):
        local_file = Path(local_path)
        if local_file.exists():
            print(f"正在從本地讀取 CSV：{local_file}")
            return pd.read_csv(local_file), f"local:{local_file}"

    print_missing_hints(local_path, normalized_url, network_err)
    raise FileNotFoundError(
        f"找不到可用的 CCASS CSV（本地：{local_path}；GitHub：{normalized_url or '未設定'}）。"
    )


def snapshot_from_daily_df(raw: pd.DataFrame) -> pd.DataFrame:
    """將 hk-ccass-alert 的單日席位明細（*_daily.csv）轉成單列日期快照。"""
    required = {"中央結算系統編號", "持股", "最後持股"}
    missing = [c for c in required if c not in raw.columns]
    if missing:
        raise KeyError(f"單日 CSV 缺少欄位：{missing}；實際欄位：{list(raw.columns)}")

    df = raw.copy()
    df["中央結算系統編號"] = df["中央結算系統編號"].astype(str).str.strip()
    df["持股"] = pd.to_numeric(df["持股"], errors="coerce").fillna(0)
    df["變動"] = pd.to_numeric(df["變動"], errors="coerce").fillna(0) if "變動" in df.columns else 0
    df["日期"] = pd.to_datetime(df["最後持股"], errors="coerce")
    df = df.dropna(subset=["日期"])
    if df.empty:
        raise ValueError("單日 CSV 沒有有效的「最後持股」日期。")

    snap_date = df["日期"].max()
    sub = df[df["日期"] == snap_date]

    def sum_shares(codes: list[str]) -> float:
        return float(sub.loc[sub["中央結算系統編號"].isin(codes), "持股"].sum())

    def sum_chg(codes: list[str]) -> float:
        return float(sub.loc[sub["中央結算系統編號"].isin(codes), "變動"].sum())

    return pd.DataFrame([{
        "Date": snap_date,
        "B01654": sum_shares(["B01654"]),
        "B01654_chg1d_snap": sum_chg(["B01654"]),
        "C00019": sum_shares(["C00019"]),
        "C00019_chg1d_snap": sum_chg(["C00019"]),
        "SB": sum_shares(["A00003", "A00004"]),
        "SB_chg1d_snap": sum_chg(["A00003", "A00004"]),
    }])


def load_and_update_ccass_history() -> pd.DataFrame:
    raw, source_info = load_raw_csv_with_fallback(
        data_source=DATA_SOURCE,
        raw_url=GITHUB_RAW_URL,
        local_path=CSV_PATH,
        cache_local=CACHE_LOCAL_ON_FETCH,
    )
    print(f"資料來源已確認 -> {source_info}")

    snap_row = snapshot_from_daily_df(raw)
    hist_path = Path(HISTORY_CSV_PATH)
    hist_path.parent.mkdir(parents=True, exist_ok=True)

    if hist_path.exists():
        hist = pd.read_csv(hist_path)
        hist["Date"] = pd.to_datetime(hist["Date"])
        hist = pd.concat([hist, snap_row], ignore_index=True)
    else:
        hist = snap_row

    hist = (
        hist.sort_values("Date")
        .drop_duplicates(subset=["Date"], keep="last")
        .set_index("Date")
    )

    for col in ["B01654", "C00019", "SB"]:
        hist[f"{col}_chg1d"] = hist[col].diff(1)
        hist[f"{col}_chg5d"] = hist[col].diff(5)

    hist.reset_index().to_csv(hist_path, index=False)
    print(f"已更新歷史序列：{hist_path}（共 {len(hist)} 日）")
    return hist


# ==========================================
# 3. 抓取股價與 GLD 日線並對齊
# ==========================================
def load_price_data(start_date: str) -> pd.DataFrame:
    px = yf.download(YF_TICKER, start=start_date, auto_adjust=True, progress=False)
    gld = yf.download(GOLD_TICKER, start=start_date, auto_adjust=True, progress=False)

    if isinstance(px.columns, pd.MultiIndex):
        px.columns = px.columns.get_level_values(0)
    if isinstance(gld.columns, pd.MultiIndex):
        gld.columns = gld.columns.get_level_values(0)

    px = px[["Close", "Volume"]].copy()
    px["MA20"] = px["Close"].rolling(20).mean()
    px["Above_MA20"] = px["Close"] > px["MA20"]

    gld["GLD_MA20"] = gld["Close"].rolling(20).mean()
    gld["GLD_Bull"] = gld["Close"] > gld["GLD_MA20"]

    px = px.join(gld[["GLD_Bull"]], how="left").ffill()

    for n in [5, 10, 20]:
        px[f"Ret_{n}d"] = px["Close"].shift(-n) / px["Close"] - 1 - COST

    return px


# ==========================================
# 4. 統計勝率與期望值
# ==========================================
def calc_stats(df: pd.DataFrame, mask: pd.Series, title: str) -> dict:
    sub = df[mask]
    record = {"scenario": title, "triggers": int(len(sub)), "horizons": {}}
    print(f"\n[{title}]  觸發次數: {len(sub)}")
    if len(sub) == 0:
        print("  -> 目前歷史樣本尚無符合條件的日期")
        return record

    for n in [5, 10, 20]:
        rets = sub[f"Ret_{n}d"].dropna()
        if len(rets) == 0:
            print(f"  持有 {n:2d} 日: 尚未滿期（樣本不足）")
            continue
        win_rate = float((rets > 0).mean())
        avg_win = float(rets[rets > 0].mean()) if (rets > 0).any() else 0.0
        avg_loss = float(rets[rets <= 0].mean()) if (rets <= 0).any() else 0.0
        expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss
        record["horizons"][f"{n}d"] = {
            "n": int(len(rets)),
            "win_rate_pct": round(win_rate * 100, 2),
            "avg_win_pct": round(avg_win * 100, 2),
            "avg_loss_pct": round(avg_loss * 100, 2),
            "expectancy_pct": round(expectancy * 100, 2),
        }
        print(
            f"  持有 {n:2d} 日 | 有效樣本: {len(rets):2d} | 勝率: {win_rate*100:5.1f}% | "
            f"均賺: {avg_win*100:5.2f}% | 均賠: {avg_loss*100:5.2f}% | 期望值: {expectancy*100:5.2f}%"
        )
    return record


def main():
    ccass = load_and_update_ccass_history()

    if len(ccass) < 6:
        print("⚠️ 累積歷史不足 6 個交易日，暫時無法計算 5 日淨流入勝率；繼續累積即可。")
        return

    start_str = (ccass.index.min() - pd.Timedelta(days=45)).strftime("%Y-%m-%d")
    px = load_price_data(start_str)

    merged = ccass.join(px, how="inner")
    if merged.empty:
        print("⚠️ CCASS 日期與股價日期對齊後為空，請檢查日期格式。")
        return

    print(
        f"已對齊 {len(merged)} 個交易日的 CCASS 與股價資料"
        f"（{merged.index.min().date()} ~ {merged.index.max().date()}）"
    )

    summary = [
        calc_stats(merged, merged["SB_chg5d"] > 0, "1. 北水 (A00003+A00004) 5日淨流入"),
        calc_stats(merged, merged["C00019_chg5d"] > 0, "2. 滙豐 (C00019) 5日淨增持"),
        calc_stats(merged, (merged["SB_chg5d"] > 0) & (merged["Above_MA20"]), "3. 北水5日淨流入 + 站上20日線"),
        calc_stats(merged, (merged["SB_chg5d"] > 0) & (merged["GLD_Bull"]), "4. 北水5日淨流入 + GLD金價多頭"),
    ]

    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)

    detail_path = out_dir / f"ccass_winrate_detail_{STOCK_CODE}.csv"
    merged.to_csv(detail_path)

    summary_path = Path(SUMMARY_JSON_PATH)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(
            {
                "stock_code": STOCK_CODE,
                "yf_ticker": YF_TICKER,
                "rows_aligned": int(len(merged)),
                "date_start": str(merged.index.min().date()),
                "date_end": str(merged.index.max().date()),
                "scenarios": summary,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n已匯出明細：{detail_path}")
    print(f"已匯出摘要：{summary_path}")


if __name__ == "__main__":
    main()
