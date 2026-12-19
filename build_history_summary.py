from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

DEFAULT_DATA_DIR = Path("data")
DEFAULT_OUT_PATH = Path("history_summary.json")
DEFAULT_TICKERS = ("06693", "01177", "00697")

DATE_COLS = (
    "最後持股", "日期", "快照日期", "交易日期",
    "date", "snapshot_date", "as_of", "trade_date", "dt",
)
BROKER_COLS = (
    "中央結算系統編號", "參與者編號", "經紀編號", "編號",
    "participant_id", "broker_id", "ccass_id", "id", "code", "seat",
)
NAME_COLS = (
    "名稱", "參與者名稱", "經紀名稱",
    "participant_name", "name", "broker_name",
)
SHARE_COLS = (
    "持股", "持股量", "持倉",
    "shareholding", "shares", "holdings", "qty", "quantity", "balance",
)
SB_IDS = {"A00003", "A00004"}


def _norm_ticker(val: Any) -> str:
    digits = "".join(ch for ch in str(val) if ch.isdigit())
    return digits.zfill(5) if digits else str(val).strip().upper()


def _find_col(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    norm_map = {re.sub(r"\s+", "", str(c)).lower(): c for c in df.columns}
    for cand in candidates:
        key = re.sub(r"\s+", "", cand).lower()
        if key in norm_map:
            return norm_map[key]
    return None


def _parse_int(val: Any) -> int:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 0
    s = re.sub(r"[^0-9.-]", "", str(val))
    if not s or s in {"-", "."}:
        return 0
    return int(round(float(s)))


def _read_csv_safe(csv_path: Path) -> pd.DataFrame | None:
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return None
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5"):
        try:
            df = pd.read_csv(csv_path, encoding=enc)
            if not df.empty:
                return df
        except Exception:
            continue
    return None


def _infer_date_from_path(path: Path, manifest: dict[str, Any] | None) -> str | None:
    if isinstance(manifest, dict):
        for key in ("date", "snapshot_date", "as_of", "latest_date"):
            if manifest.get(key):
                return str(manifest[key])[:10]
    m = re.search(r"(20\d{2}-?\d{2}-?\d{2})", path.name)
    if not m:
        return None
    raw = m.group(1).replace("-", "")
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"


def _extract_snapshot_from_csv(csv_path: Path, fallback_date: str | None) -> dict[str, Any] | None:
    df = _read_csv_safe(csv_path)
    if df is None or df.empty:
        return None

    date_col = _find_col(df, DATE_COLS)
    broker_col = _find_col(df, BROKER_COLS)
    share_col = _find_col(df, SHARE_COLS)
    name_col = _find_col(df, NAME_COLS)

    sb_col = _find_col(df, ("southbound_shares", "sb_shares"))
    c19_col = _find_col(df, ("c00019_shares", "hsbc_shares"))
    b01_col = _find_col(df, ("b01654_shares",))
    if sb_col and c19_col:
        row = df.iloc[-1]
        dt = str(row[date_col])[:10] if date_col else (fallback_date or "unknown")
        return {
            "date": dt,
            "southbound_shares": _parse_int(row[sb_col]),
            "c00019_shares": _parse_int(row[c19_col]),
            "b01654_shares": _parse_int(row[b01_col]) if b01_col else 0,
        }

    if not broker_col or not share_col:
        return None

    dt = fallback_date
    if date_col:
        vals = df[date_col].dropna().astype(str).str.strip()
        vals = vals[vals != ""]
        if not vals.empty:
            mode_vals = vals.mode()
            dt = str(mode_vals.iloc[0] if not mode_vals.empty else vals.iloc[-1])[:10]
    if not dt:
        dt = pd.Timestamp.utcnow().strftime("%Y-%m-%d")

    sb_total = 0
    c19_total = 0
    b01_total = 0

    for _, r in df.iterrows():
        pid = str(r[broker_col]).strip().upper()
        pname = str(r[name_col]).upper() if name_col and pd.notna(r[name_col]) else ""
        shares = _parse_int(r[share_col])

        if pid in SB_IDS or "CHINA CONNECT" in pname or "STOCK CONNECT" in pname or "中國證券登記結算" in pname:
            sb_total += shares
        if pid == "C00019" or "HSBC" in pname or "滙豐" in pname or "匯豐" in pname:
            c19_total += shares
        if pid == "B01654" or "中國國際金融" in pname:
            b01_total += shares

    return {
        "date": dt,
        "southbound_shares": sb_total,
        "c00019_shares": c19_total,
        "b01654_shares": b01_total,
    }


def _load_existing_tickers(data_dir: Path, out_path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for candidate in (out_path, data_dir / "history_summary.json"):
        if not candidate.exists():
            continue
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:
            continue
        tickers = payload.get("tickers") if isinstance(payload, dict) else None
        if not isinstance(tickers, dict):
            continue
        for raw_t, info in tickers.items():
            t = _norm_ticker(raw_t)
            if isinstance(info, dict) and isinstance(info.get("series"), list) and len(info["series"]) > 0:
                result.setdefault(t, info)
    return result


def _rolling_sum(series: list[dict[str, Any]], key: str, window: int) -> int:
    vals = [row[key] for row in series[-window:] if row.get(key) is not None]
    return int(sum(vals)) if vals else 0


def build_summary(
    data_dir: Path = DEFAULT_DATA_DIR,
    out_path: Path = DEFAULT_OUT_PATH,
    tickers: tuple[str, ...] = DEFAULT_TICKERS,
) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] | None = None
    manifest_path = data_dir / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = None

    existing_tickers = _load_existing_tickers(data_dir, out_path)
    tracked = sorted({_norm_ticker(t) for t in tickers})
    tickers_payload: dict[str, dict[str, Any]] = {}

    for ticker in tracked:
        by_date: dict[str, dict[str, Any]] = {}

        old_info = existing_tickers.get(ticker)
        if old_info:
            for old in old_info.get("series", []):
                dt = str(old.get("date", ""))[:10]
                if dt and dt != "unknown":
                    by_date[dt] = {
                        "date": dt,
                        "southbound_shares": _parse_int(old.get("southbound_shares")),
                        "c00019_shares": _parse_int(old.get("c00019_shares")),
                        "b01654_shares": _parse_int(old.get("b01654_shares")),
                    }

        for suffix in ("_prev.csv", "_daily.csv"):
            csv_file = data_dir / f"{ticker}{suffix}"
            snap = _extract_snapshot_from_csv(csv_file, _infer_date_from_path(csv_file, manifest))
            if snap and snap["date"] != "unknown":
                by_date[snap["date"]] = {
                    "date": snap["date"],
                    "southbound_shares": snap["southbound_shares"],
                    "c00019_shares": snap["c00019_shares"],
                    "b01654_shares": snap["b01654_shares"],
                }

        ordered_dates = sorted(by_date.keys())
        if not ordered_dates and old_info:
            tickers_payload[ticker] = old_info
            continue

        series: list[dict[str, Any]] = []
        prev_sb: int | None = None
        prev_c19: int | None = None
        prev_b01: int | None = None

        for idx, dt in enumerate(ordered_dates):
            cur = by_date[dt]
            sb = cur["southbound_shares"]
            c19 = cur["c00019_shares"]
            b01 = cur["b01654_shares"]
            is_baseline = idx == 0

            if is_baseline or prev_sb is None or prev_c19 is None or prev_b01 is None:
                sb_flow = None
                c19_flow = None
                b01_flow = None
                sb_pct = None
                c19_pct = None
            else:
                sb_flow = sb - prev_sb
                c19_flow = c19 - prev_c19
                b01_flow = b01 - prev_b01
                sb_pct = round((sb_flow / prev_sb) * 100, 4) if prev_sb else None
                c19_pct = round((c19_flow / prev_c19) * 100, 4) if prev_c19 else None

            series.append({
                "date": dt,
                "is_baseline": is_baseline,
                "southbound_shares": sb,
                "c00019_shares": c19,
                "b01654_shares": b01,
                "southbound_flow": sb_flow,
                "c00019_flow": c19_flow,
                "b01654_flow": b01_flow,
                "southbound_pct": sb_pct,
                "c00019_pct": c19_pct,
            })
            prev_sb, prev_c19, prev_b01 = sb, c19, b01

        tickers_payload[ticker] = {
            "snapshot_days": len(series),
            "latest_date": series[-1]["date"] if series else None,
            "sb_5d": _rolling_sum(series, "southbound_flow", 5),
            "sb_20d": _rolling_sum(series, "southbound_flow", 20),
            "c19_5d": _rolling_sum(series, "c00019_flow", 5),
            "c19_20d": _rolling_sum(series, "c00019_flow", 20),
            "b01_5d": _rolling_sum(series, "b01654_flow", 5),
            "b01_20d": _rolling_sum(series, "b01654_flow", 20),
            "series": series,
        }

    payload: dict[str, Any] = {
        "generated_at": pd.Timestamp.utcnow().isoformat(),
        "data_dir": str(data_dir),
        "tickers": tickers_payload,
    }

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    (data_dir / "history_summary.json").write_text(text, encoding="utf-8")
    return payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build history_summary.json from per-ticker CCASS CSVs.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--tickers", nargs="*", default=list(DEFAULT_TICKERS))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    payload = build_summary(
        data_dir=args.data_dir,
        out_path=args.out,
        tickers=tuple(args.tickers),
    )
    counts = {k: v["snapshot_days"] for k, v in payload["tickers"].items()}
    print(f"Wrote {args.out} and {args.data_dir / 'history_summary.json'} | snapshot_days={counts}")


if __name__ == "__main__":
    main()
