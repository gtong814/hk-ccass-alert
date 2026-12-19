from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

DEFAULT_DATA_DIR = Path("data")
DEFAULT_OUT_PATH = Path("history_summary.json")
DEFAULT_TICKERS = ("06693", "01177", "00697")
SB_IDS = {"A00003", "A00004"}


def _norm_ticker(v: Any) -> str:
    digits = "".join(ch for ch in str(v) if ch.isdigit())
    return digits.zfill(5) if digits else str(v).strip().upper()


def _to_int(v: Any) -> int:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return 0
    s = re.sub(r"[^0-9.-]", "", str(v))
    if not s or s in {"-", "."}:
        return 0
    return int(round(float(s)))


def _read_csv(path: Path) -> pd.DataFrame | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5", "latin1"):
        try:
            df = pd.read_csv(path, encoding=enc)
            if not df.empty:
                return df
        except Exception:
            continue
    return None


def _find_col(df: pd.DataFrame, keys: tuple[str, ...]) -> str | None:
    norm_cols = {c: re.sub(r"\s+", "", str(c)).lower() for c in df.columns}
    for k in keys:
        kl = k.lower()
        for col, ncol in norm_cols.items():
            if kl in ncol:
                return col
    return None


def _parse_snapshot(path: Path, fallback_date: str) -> dict[str, Any] | None:
    df = _read_csv(path)
    if df is None:
        return None

    id_col = _find_col(df, ("中央結算系統編號", "編號", "participant_id", "broker_id", "id", "code"))
    name_col = _find_col(df, ("名稱", "name"))
    share_col = _find_col(df, ("持股", "shareholding", "shares", "holdings", "qty"))
    date_col = _find_col(df, ("最後持股", "日期", "date", "as_of"))
    if not id_col or not share_col:
        return None

    snap_date = fallback_date
    if date_col:
        vals = df[date_col].dropna().astype(str).str.strip()
        vals = vals[vals != ""]
        if not vals.empty:
            m = re.search(r"20\d{2}-\d{2}-\d{2}", vals.mode().iloc[0])
            if m:
                snap_date = m.group(0)

    sb = c19 = b01 = 0
    for _, row in df.iterrows():
        pid = str(row[id_col]).strip().upper()
        pname = str(row[name_col]).upper() if name_col and pd.notna(row[name_col]) else ""
        sh = _to_int(row[share_col])

        if pid in SB_IDS or "CHINA CONNECT" in pname or "中國證券登記結算" in pname:
            sb += sh
        if pid == "C00019" or "HSBC" in pname or "滙豐" in pname or "匯豐" in pname:
            c19 += sh
        if pid == "B01654" or "中國國際金融" in pname:
            b01 += sh

    return {
        "date": snap_date,
        "southbound_shares": sb,
        "c00019_shares": c19,
        "b01654_shares": b01,
    }


def _load_existing_series(paths: tuple[Path, ...]) -> dict[str, dict[str, dict[str, Any]]]:
    merged: dict[str, dict[str, dict[str, Any]]] = {}
    for p in paths:
        if not p.exists():
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        tickers = obj.get("tickers") if isinstance(obj, dict) else None
        if not isinstance(tickers, dict):
            continue
        for raw_t, info in tickers.items():
            t = _norm_ticker(raw_t)
            series = info.get("series") if isinstance(info, dict) else None
            if not isinstance(series, list):
                continue
            for row in series:
                d = str(row.get("date", ""))[:10]
                if re.match(r"^20\d{2}-\d{2}-\d{2}$", d):
                    merged.setdefault(t, {})[d] = {
                        "date": d,
                        "southbound_shares": _to_int(row.get("southbound_shares")),
                        "c00019_shares": _to_int(row.get("c00019_shares")),
                        "b01654_shares": _to_int(row.get("b01654_shares")),
                    }
    return merged


def _rolling_sum(series: list[dict[str, Any]], key: str, window: int) -> int:
    vals = [r[key] for r in series[-window:] if r.get(key) is not None]
    return int(sum(vals)) if vals else 0


def _collect_snapshots(data_dir: Path, ticker: str, by_date: dict[str, dict[str, Any]]) -> None:
    history_dir = data_dir.parent / "history"
    if history_dir.exists():
        for snap_dir in sorted(history_dir.iterdir()):
            if not snap_dir.is_dir():
                continue
            for name in (f"{ticker}_daily.csv", f"{ticker}_prev.csv"):
                f = snap_dir / name
                if not f.exists():
                    continue
                fallback = (
                    snap_dir.name
                    if re.match(r"^20\d{2}-\d{2}-\d{2}$", snap_dir.name)
                    else dt.datetime.fromtimestamp(f.stat().st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%d")
                )
                snap = _parse_snapshot(f, fallback)
                if snap:
                    by_date.setdefault(snap["date"], snap)

    for suffix in ("_prev.csv", "_daily.csv"):
        f = data_dir / f"{ticker}{suffix}"
        if not f.exists():
            continue
        fallback = dt.datetime.fromtimestamp(f.stat().st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%d")
        snap = _parse_snapshot(f, fallback)
        if snap:
            by_date[snap["date"]] = snap


def build_summary(data_dir: Path, out_path: Path, tickers: tuple[str, ...]) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    existing = _load_existing_series((out_path, data_dir / "history_summary.json"))
    tickers_out: dict[str, dict[str, Any]] = {}

    for raw_t in tickers:
        t = _norm_ticker(raw_t)
        by_date = dict(existing.get(t, {}))
        _collect_snapshots(data_dir, t, by_date)

        dates = sorted(by_date.keys())
        series: list[dict[str, Any]] = []
        prev: dict[str, Any] | None = None

        for idx, d in enumerate(dates):
            cur = by_date[d]
            is_baseline = idx == 0 or prev is None
            if is_baseline:
                sb_flow = c19_flow = b01_flow = sb_pct = c19_pct = None
            else:
                sb_flow = cur["southbound_shares"] - prev["southbound_shares"]
                c19_flow = cur["c00019_shares"] - prev["c00019_shares"]
                b01_flow = cur["b01654_shares"] - prev["b01654_shares"]
                sb_pct = round(sb_flow / prev["southbound_shares"] * 100, 4) if prev["southbound_shares"] else None
                c19_pct = round(c19_flow / prev["c00019_shares"] * 100, 4) if prev["c00019_shares"] else None

            series.append(
                {
                    "date": d,
                    "is_baseline": is_baseline,
                    "southbound_shares": cur["southbound_shares"],
                    "c00019_shares": cur["c00019_shares"],
                    "b01654_shares": cur["b01654_shares"],
                    "southbound_flow": sb_flow,
                    "c00019_flow": c19_flow,
                    "b01654_flow": b01_flow,
                    "southbound_pct": sb_pct,
                    "c00019_pct": c19_pct,
                }
            )
            prev = cur

        tickers_out[t] = {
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

    payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "data_dir": str(data_dir),
        "tickers": tickers_out,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    out_path.write_text(text, encoding="utf-8")
    (data_dir / "history_summary.json").write_text(text, encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--tickers", nargs="*", default=list(DEFAULT_TICKERS))
    args = parser.parse_args()

    payload = build_summary(args.data_dir, args.out, tuple(args.tickers))
    counts = {k: v["snapshot_days"] for k, v in payload["tickers"].items()}
    print(f"Wrote {args.out} and {args.data_dir / 'history_summary.json'} | snapshot_days={counts}")


if __name__ == "__main__":
    main()
