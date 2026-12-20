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
DEFAULT_UNIVERSE_CSV = Path("data/ggt_universe.csv")
DEFAULT_TICKERS = ("06693", "01177", "00697")

SB_IDS = {"A00003", "A00004"}
BROKER_KEYS = {
    "c00019": ("C00019", ("HSBC", "滙豐", "匯豐")),
    "b01654": ("B01654", ("中國國際金融", "CICC")),
    "b01274": ("B01274", ("MORGAN STANLEY", "摩根士丹利")),
    "b01451": ("B01451", ("GOLDMAN SACHS", "高盛")),
    "b01224": ("B01224", ("MERRILL LYNCH", "BOFA", "美林")),
    "b01110": ("B01110", ("J.P. MORGAN", "JP MORGAN", "摩根大通")),
    "c00010": ("C00010", ("CITIBANK", "CITI", "花旗")),
}


def _norm_ticker(v: Any) -> str:
    digits = "".join(ch for ch in str(v) if ch.isdigit())
    return digits.zfill(5) if digits else str(v).strip().upper()


def _norm_pid(v: Any) -> str:
    s = str(v).strip().upper()
    m = re.match(r"^([A-Z])0*(\d+)$", s)
    if m:
        return f"{m.group(1)}{m.group(2).zfill(5)}"
    return s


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


def _empty_shares_record(snap_date: str) -> dict[str, Any]:
    rec: dict[str, Any] = {"date": snap_date, "southbound_shares": 0}
    for k in BROKER_KEYS:
        rec[f"{k}_shares"] = 0
    return rec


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

    rec = _empty_shares_record(snap_date)
    for _, row in df.iterrows():
        pid = _norm_pid(row[id_col])
        pname = str(row[name_col]).upper() if name_col and pd.notna(row[name_col]) else ""
        sh = _to_int(row[share_col])

        if pid in SB_IDS or "CHINA CONNECT" in pname or "中國證券登記結算" in pname:
            rec["southbound_shares"] += sh

        for k, (code, names) in BROKER_KEYS.items():
            if pid == code or any(n in pname for n in names):
                rec[f"{k}_shares"] += sh

    return rec


def _load_universe_tickers(
    data_dir: Path,
    universe_csv: Path,
    cli_tickers: list[str] | None,
    max_tickers: int,
) -> tuple[str, ...]:
    if cli_tickers:
        codes = [_norm_ticker(t) for t in cli_tickers if str(t).strip()]
        return tuple(dict.fromkeys(codes))[:max_tickers]

    codes: list[str] = []
    if universe_csv.exists():
        df_u = _read_csv(universe_csv)
        if df_u is not None:
            col = _find_col(df_u, ("code", "stock", "ticker", "代號", "代碼")) or df_u.columns[0]
            for v in df_u[col].dropna():
                t = _norm_ticker(v)
                if t and t not in codes:
                    codes.append(t)

    if not codes:
        for jpath in (data_dir / "ggt_universe_summary.json", data_dir / "manifest.json"):
            if jpath.exists():
                try:
                    obj = json.loads(jpath.read_text(encoding="utf-8"))
                    raw_list = obj.get("codes") if isinstance(obj.get("codes"), list) else []
                    if not raw_list and isinstance(obj.get("stocks"), list):
                        raw_list = [s.get("code") for s in obj["stocks"] if isinstance(s, dict)]
                    for v in raw_list:
                        t = _norm_ticker(v)
                        if t and t not in codes:
                            codes.append(t)
                    if codes:
                        break
                except Exception:
                    continue

    if not codes:
        codes = list(DEFAULT_TICKERS)

    ordered: list[str] = []
    for core in DEFAULT_TICKERS:
        if core in codes and core not in ordered:
            ordered.append(core)
    for t in codes:
        if t not in ordered:
            ordered.append(t)
    return tuple(ordered[:max_tickers])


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
                if not re.match(r"^20\d{2}-\d{2}-\d{2}$", d):
                    continue
                rec = _empty_shares_record(d)
                rec["southbound_shares"] = _to_int(row.get("southbound_shares"))
                for k in BROKER_KEYS:
                    rec[f"{k}_shares"] = _to_int(row.get(f"{k}_shares"))
                merged.setdefault(t, {})[d] = rec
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

        t_hist_dir = history_dir / ticker
        if t_hist_dir.is_dir():
            for f in sorted(t_hist_dir.glob("ccass_*.csv")):
                m = re.search(r"20\d{2}-\d{2}-\d{2}", f.stem)
                fallback = m.group(0) if m else dt.datetime.fromtimestamp(f.stat().st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%d")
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


def build_summary(
    data_dir: Path,
    out_path: Path,
    tickers: tuple[str, ...],
    max_series_days: int = 60,
    compact: bool = False,
) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    existing_all = _load_existing_series((out_path, data_dir / "history_summary.json"))
    tickers_out: dict[str, dict[str, Any]] = {}

    for raw_t in tickers:
        t = _norm_ticker(raw_t)
        by_date = dict(existing_all.get(t, {}))
        _collect_snapshots(data_dir, t, by_date)

        dates = sorted(by_date.keys())
        series: list[dict[str, Any]] = []
        prev: dict[str, Any] | None = None

        for idx, d in enumerate(dates):
            cur = by_date[d]
            is_baseline = idx == 0 or prev is None
            row: dict[str, Any] = {
                "date": d,
                "is_baseline": is_baseline,
                "southbound_shares": cur["southbound_shares"],
            }
            for k in BROKER_KEYS:
                row[f"{k}_shares"] = cur[f"{k}_shares"]

            if is_baseline:
                row["southbound_flow"] = None
                row["southbound_pct"] = None
                for k in BROKER_KEYS:
                    row[f"{k}_flow"] = None
                row["c00019_pct"] = None
            else:
                sb_flow = cur["southbound_shares"] - prev["southbound_shares"]
                row["southbound_flow"] = sb_flow
                row["southbound_pct"] = round(sb_flow / prev["southbound_shares"] * 100, 4) if prev["southbound_shares"] else None
                for k in BROKER_KEYS:
                    row[f"{k}_flow"] = cur[f"{k}_shares"] - prev[f"{k}_shares"]
                c19_flow = row["c00019_flow"]
                row["c00019_pct"] = round(c19_flow / prev["c00019_shares"] * 100, 4) if prev["c00019_shares"] else None

            series.append(row)
            prev = cur

        trimmed_series = series[-max_series_days:] if max_series_days > 0 else series
        entry: dict[str, Any] = {
            "snapshot_days": len(series),
            "latest_date": series[-1]["date"] if series else None,
            "latest_sb_shares": series[-1]["southbound_shares"] if series else 0,
            "latest_sb_flow": series[-1]["southbound_flow"] if series else None,
            "sb_5d": _rolling_sum(series, "southbound_flow", 5),
            "sb_20d": _rolling_sum(series, "southbound_flow", 20),
            "series": trimmed_series,
        }
        for k in BROKER_KEYS:
            entry[f"{k}_5d"] = _rolling_sum(series, f"{k}_flow", 5)
            entry[f"{k}_20d"] = _rolling_sum(series, f"{k}_flow", 20)

        tickers_out[t] = entry

    payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "data_dir": str(data_dir),
        "ticker_count": len(tickers_out),
        "brokers": {k: v[0] for k, v in BROKER_KEYS.items()},
        "tickers": tickers_out,
    }
    text = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if compact
        else json.dumps(payload, ensure_ascii=False, indent=2)
    )
    out_path.write_text(text, encoding="utf-8")
    (data_dir / "history_summary.json").write_text(text, encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--universe", type=Path, default=DEFAULT_UNIVERSE_CSV)
    parser.add_argument("--max-tickers", type=int, default=500)
    parser.add_argument("--max-series-days", type=int, default=60)
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--tickers", nargs="*", default=None)
    args = parser.parse_args()

    tickers = _load_universe_tickers(args.data_dir, args.universe, args.tickers, args.max_tickers)
    payload = build_summary(
        args.data_dir,
        args.out,
        tickers,
        max_series_days=args.max_series_days,
        compact=args.compact,
    )
    active = sum(1 for v in payload["tickers"].values() if v["snapshot_days"] > 0)
    print(
        f"Wrote {args.out} and {args.data_dir / 'history_summary.json'} | "
        f"tickers={len(tickers)} (with_snapshots={active})"
    )


if __name__ == "__main__":
    main()
