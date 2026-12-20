import json
import os
import re
from pathlib import Path
import pandas as pd
import requests

OUT_CSV = Path("data/ggt_universe.csv")
CORE_CODES = ["06693", "01177", "00697"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.hkexnews.hk/",
}


def norm_code(raw) -> str:
    digits = re.sub(r"[^0-9]", "", str(raw or "").upper().replace(".HK", ""))
    return digits.zfill(5) if digits else ""


def fetch_from_akshare() -> list[str]:
    try:
        import akshare as ak
        codes = []
        for fn_name in (
            "stock_hk_ggt_components_em",
            "stock_hk_stock_connect_spot_em",
        ):
            fn = getattr(ak, fn_name, None)
            if not fn:
                continue
            df = fn()
            if df is None or df.empty:
                continue
            col = next(
                (c for c in df.columns if any(k in str(c) for k in ("代碼", "代號", "code", "symbol"))),
                df.columns[0],
            )
            for v in df[col].dropna():
                c = norm_code(v)
                if c and c not in codes:
                    codes.append(c)
            if len(codes) >= 100:
                break
        return codes
    except Exception as e:
        print(f"⚠️ akshare 失敗：{e}")
        return []


def fetch_from_eastmoney_api() -> list[str]:
    """備援 1：東方錢程港股通（滬+深）清單 API"""
    codes = []
    # fs 參數：港股通成分股常見篩選（116 港股通相關）
    urls = [
        "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=1000&po=1&np=1&fltt=2&invt=2&fid=f3&fs=b:D audits&fields=f12",
        "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=1000&po=1&np=1&fltt=2&invt=2&fid=f12&fs=m:128,m:129,m:130,m:131,m:132,m:133,m:134&fields=f12,f100",
    ]
    for url in urls:
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
            diff = (data.get("data") or {}).get("diff") or []
            for item in diff:
                if isinstance(item, dict):
                    c = norm_code(item.get("f12"))
                    if c and c not in codes:
                        codes.append(c)
            if len(codes) >= 100:
                break
        except Exception as e:
            print(f"⚠️ Eastmoney 備援失敗：{e}")
    return codes


def fetch_from_env_or_repo_json() -> list[str]:
    """備援 2：環境變數 GGT_CODES 或 repo 內現有 json"""
    codes = []
    env_codes = os.getenv("GGT_CODES", "")
    for x in env_codes.split(","):
        c = norm_code(x)
        if c and c not in codes:
            codes.append(c)

    for p in (Path("data/ggt_universe_summary.json"), Path("data/manifest.json")):
        if p.exists():
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
                raw = obj.get("codes") if isinstance(obj.get("codes"), list) else []
                if not raw and isinstance(obj.get("stocks"), list):
                    raw = [s.get("code") for s in obj["stocks"] if isinstance(s, dict)]
                for x in raw:
                    c = norm_code(x)
                    if c and c not in codes:
                        codes.append(c)
            except Exception:
                pass
    return codes


def main():
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    codes = fetch_from_akshare()
    if len(codes) < 100:
        extra = fetch_from_eastmoney_api()
        for c in extra:
            if c not in codes:
                codes.append(c)

    if len(codes) < 100:
        extra = fetch_from_env_or_repo_json()
        for c in extra:
            if c not in codes:
                codes.append(c)

    # 保留舊 CSV 作為最後兜底，避免重跑時變空
    old_codes = []
    if OUT_CSV.exists():
        try:
            df_old = pd.read_csv(OUT_CSV, dtype=str)
            col = "code" if "code" in df_old.columns else df_old.columns[0]
            old_codes = [norm_code(v) for v in df_old[col].dropna() if norm_code(v)]
        except Exception:
            pass

    merged = []
    for c in CORE_CODES + codes + old_codes:
        if c and c not in merged:
            merged.append(c)

    merged = merged[:600]  # 涵蓋港股通約 500+ 隻
    pd.DataFrame({"code": merged}).to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    print(f"✅ 已更新 {OUT_CSV}，共 {len(merged)} 隻股份（新抓={len(codes)}）")


if __name__ == "__main__":
    main()
