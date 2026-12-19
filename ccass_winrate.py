from pathlib import Path
from urllib.error import HTTPError, URLError
import glob
import os
import numpy as np
import pandas as pd
import yfinance as yf

# ==========================================
# 1. 設定區
# ==========================================
# 支援 "auto"（先 GitHub 再本地）、"github"、"local"
DATA_SOURCE = "auto"

# 填入你的 GitHub raw CSV 網址（若留空則只走本地）
GITHUB_RAW_URL = (
    "https://raw.githubusercontent.com/gtong814/hk-ccass-scanner/main/data/ccass_history.csv"
)

# 本地 CSV 備援路徑（Colab / GitHub Actions 工作目錄）
CSV_PATH = "data/ccass_history.csv"
CACHE_LOCAL_ON_FETCH = True  # 從 GitHub 抓成功時，是否順手存一份到本地快取

TARGET_STOCK = "06693"
YF_TICKER = "6693.HK"
GOLD_TICKER = "GLD"
COST = 0.003  # 港股來回交易成本估算約 0.3%

# 欄位名稱對應（左邊程式內部用，右邊依你 CSV 實際表頭調整）
COL_MAP = {
    "date": "date",
    "stock": "stock_code",
    "b01654": "B01654_shares",
    "c00019": "C00019_shares",
    "southbound": "SB_shares",
}


# ==========================================
# 2. 網址正規化與資料載入（含清楚錯誤提示）
# ==========================================
def normalize_github_raw_url(url: str) -> str:
    """若使用者貼的是 github.com/.../blob/... 網址，自動轉成 raw.githubusercontent.com。"""
    url = (url or "").strip()
    if "github.com/" in url and "/blob/" in url:
        return (
            url.replace("https://github.com/", "https://raw.githubusercontent.com/")
            .replace("/blob/", "/")
        )
    return url


def print_missing_hints(csv_path: str, raw_url: str, network_err: str | None = None):
    cwd = os.getcwd()
    found_csvs = sorted(glob.glob("**/*.csv", recursive=True))[:15]

    print("\n❌ 無法載入 CCASS 歷史 CSV，請檢查以下項目：")
    print(f"  1. 目前工作目錄：{cwd}")
    print(f"  2. 本地目標路徑：{Path(csv_path).resolve()}（存在：{Path(csv_path).exists()}）")
    print(f"  3. GitHub Raw 網址：{raw_url or '（未設定）'}")
    if network_err:
        print(f"  4. 遠端讀取錯誤：{network_err}")
    if found_csvs:
        print("  5. 目前目錄下偵測到的 CSV 檔案（可改用其中之一）：")
        for p in found_csvs:
            print(f"     - {p}")
    else:
        print("  5. 目前目錄下沒有找到任何 .csv 檔案。若在 Colab，可先上傳或確認 repo 分支/檔名是否正確。")


def load_raw_csv_with_fallback(
    data_source: str,
    raw_url: str,
    local_path: str,
    cache_local: bool = True,
) -> tuple[pd.DataFrame, str]:
    normalized_url = normalize_github_raw_url(raw_url)
    network_err = None

    # 嘗試從 GitHub Raw 讀取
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

    # 嘗試從本地讀取
    if data_source in ("auto", "local"):
        local_file = Path(local_path)
        if local_file.exists():
            print(f"正在從本地讀取 CSV：{local_file}")
            return pd.read_csv(local_file), f"local:{local_file}"

    print_missing_hints(local_path, normalized_url, network_err)
    raise FileNotFoundError(
        f"找不到可用的 CCASS CSV（本地：{local_path}；GitHub：{normalized_url or '未設定'}）。"
    )


def load_ccass_data() -> pd.DataFrame:
    raw, source_info = load_raw_csv_with_fallback(
        data_source=DATA_SOURCE,
        raw_url=GITHUB_RAW_URL,
        local_path=CSV_PATH,
        cache_local=CACHE_LOCAL_ON_FETCH,
    )
    print(f"資料來源已確認 -> {source_info}")

    # 篩選 06693（若 CSV 有 stock 欄位）
    if COL_MAP["stock"] in raw.columns:
        raw[COL_MAP["stock"]] = raw[COL_MAP["stock"]].astype(str).str.zfill(5)
        raw = raw[raw[COL_MAP["stock"]] == TARGET_STOCK.zfill(5)].copy()

    missing_cols = [
        COL_MAP[k] for k in ("date", "b01654", "c00019", "southbound") if COL_MAP[k] not in raw.columns
    ]
    if missing_cols:
        raise KeyError(
            f"CSV 缺少必要欄位：{missing_cols}；實際欄位為：{list(raw.columns)}。請調整 COL_MAP。"
        )

    df = pd.DataFrame()
    df["Date"] = pd.to_datetime(raw[COL_MAP["date"]])
    df["B01654"] = pd.to_numeric(raw[COL_MAP["b01654"]], errors="coerce")
    df["C00019"] = pd.to_numeric(raw[COL_MAP["c00019"]], errors="coerce")
    df["SB"] = pd.to_numeric(raw[COL_MAP["southbound"]], errors="coerce")

    df = df.sort_values("Date").drop_duplicates(subset=["Date"], keep="last").set_index("Date")

    for col in ["B01654", "C00019", "SB"]:
        df[f"{col}_chg1d"] = df[col].diff(1)
        df[f"{col}_chg5d"] = df[col].diff(5)

    return df


# ==========================================
# 3. 抓取 6693.HK 與 GLD 日線並對齊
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
def print_stats(df: pd.DataFrame, mask: pd.Series, title: str):
    sub = df[mask]
    print(f"\n[{title}]  觸發次數: {len(sub)}")
    if len(sub) == 0:
        print("  -> 目前歷史樣本尚無符合條件的日期")
        return

    for n in [5, 10, 20]:
        rets = sub[f"Ret_{n}d"].dropna()
        if len(rets) == 0:
            print(f"  持有 {n:2d} 日: 尚未滿期（樣本不足）")
            continue
        win_rate = (rets > 0).mean()
        avg_win = rets[rets > 0].mean() if (rets > 0).any() else 0.0
        avg_loss = rets[rets <= 0].mean() if (rets <= 0).any() else 0.0
        expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss
        print(
            f"  持有 {n:2d} 日 | 有效樣本: {len(rets):2d} | 勝率: {win_rate*100:5.1f}% | "
            f"均賺: {avg_win*100:5.2f}% | 均賠: {avg_loss*100:5.2f}% | 期望值: {expectancy*100:5.2f}%"
        )


def main():
    ccass = load_ccass_data()
    start_str = (ccass.index.min() - pd.Timedelta(days=40)).strftime("%Y-%m-%d")
    px = load_price_data(start_str)

    merged = ccass.join(px, how="inner")
    print(
        f"已對齊 {len(merged)} 個交易日的 CCASS 與股價資料"
        f"（{merged.index.min().date()} ~ {merged.index.max().date()}）"
    )

    print_stats(merged, merged["SB_chg5d"] > 0, "1. 北水 (A00003+A00004) 5日淨流入")
    print_stats(merged, merged["C00019_chg5d"] > 0, "2. 滙豐 (C00019) 5日淨增持")
    print_stats(merged, (merged["SB_chg5d"] > 0) & (merged["Above_MA20"]), "3. 北水5日淨流入 + 站上20日線")
    print_stats(merged, (merged["SB_chg5d"] > 0) & (merged["GLD_Bull"]), "4. 北水5日淨流入 + GLD金價多頭")

    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)
    detail_path = out_dir / "ccass_winrate_detail.csv"
    merged.to_csv(detail_path)
    print(f"\n已將對齊後的明細匯出至 {detail_path}")


if __name__ == "__main__":
    main()
