import os
import re
from pathlib import Path
import pandas as pd
import requests

OUT_CSV = Path("data/ggt_universe.csv")
CORE_CODES = ["06693", "01177", "00697"]


def norm_code(raw) -> str:
    digits = re.sub(r"[^0-9]", "", str(raw or "").upper().replace(".HK", ""))
    return digits.zfill(5) if digits else ""


def fetch_from_akshare() -> list[str]:
    try:
        import akshare as ak
        codes = []
        for fn_name in ("stock_hk_ggt_components_em", "stock_hk_stock_connect_spot_em"):
            fn = getattr(ak, fn_name, None)
            if not fn:
                continue
            df = fn()
            if df is None or df.empty:
                continue
            col = next((c for c in df.columns if any(k in str(c) for k in ("代碼", "代號", "code", "symbol"))), df.columns[0])
            for v in df[col].dropna():
                c = norm_code(v)
                if c and c not in codes:
                    codes.append(c)
            if len(codes) >= 100:
                break
        return codes
    except Exception as e:
        print(f"⚠️ akshare 抓港股通失敗：{e}")
        return []


def fetch_from_existing_repos_or_env() -> list[str]:
    env_codes = os.getenv("GGT_CODES", "")
    codes = [norm_code(x) for x in env_codes.split(",") if norm_code(x)]
    return list(dict.fromkeys(codes))


def main():
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    codes = fetch_from_akshare()
    if not codes:
        codes = fetch_from_existing_repos_or_env()

    # 確保核心股喺最前，再接現有名單（避免重跑時清零）
    existing = []
    if OUT_CSV.exists():
        try:
            df_old = pd.read_csv(OUT_CSV, dtype=str)
            if "code" in df_old.columns:
                existing = [norm_code(v) for v in df_old["code"].dropna() if norm_code(v)]
        except Exception:
            pass

    merged = []
    for c in CORE_CODES + codes + existing:
        if c and c not in merged:
            merged.append(c)

    df_out = pd.DataFrame({"code": merged})
    df_out.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    print(f"✅ 已更新 {OUT_CSV}，共 {len(merged)} 隻股份")


if __name__ == "__main__":
    main()
