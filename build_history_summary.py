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


def _norm_ticker(val: Any) -> str:
    digits = "".join(ch for ch in str(val) if ch.isdigit())
    return digits.zfill(5) if digits else str(val).strip().upper()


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
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5", "latin1"):
        try:
            df = pd.read_csv(csv_path, encoding=enc)
            if not df.empty:
                return df
        except Exception:
            continue
    return None


def _pick_col(df: pd.DataFrame, keywords: tuple[str, ...]) -> str | None:
    cols = list(df.columns)
    for kw in keywords:
        for c in cols:
            if kw.lower() in re.sub(r"\s+", "", str(c)).lower():
                return c
    return None


def _extract_snapshot(csv_path: Path, fallback_date: str) -> dict[str, Any] | None:
    df = _read_csv_safe(csv_path)
    if df is None or df.empty:
        print(f"[WARN] {csv_path.name}: empty or unreadable")
        return None

    id_col = _pick_col(df, ("中央結算系統編號", "編號", "participant_id", "broker_id", "id", "code"))
    name_col = _pick_col(df, ("名稱", "name"))
    share_col = _pick_col(df, ("持股", "shareholding", "shares", "holdings", "qty"))
    date_col = _pick_col(df, ("最後持股", "日期", "date", "as_of"))

    if not id_col or not share_col:
        print(f"[WARN] {csv_path.name}: missing cols id={id_col}, share={share_col}, cols={list(df.columns)}")
        return None

    snap_date = fallback_date
    if date_col:
        vals = df[date_col].dropna().astype(str).str.strip()
        vals = vals[vals != ""]
        if not vals.empty:
            m = re.search(r"20\d{2}-\d{2}-\d{2}", vals.mode().iloc[0])
            if m:
                snap_date = m.group(0)

    sb_total = 0
    c19_total = 0
    b01_total = 0

    for _, r in df.iterrows():
        pid = str(r[id_col]).strip().upper()
        pname = str(r[name_col]).upper() if name_col and pd.notna(r[name_col]) else ""
        shares = _parse_int(r[share_col])

        if pid in SB_IDS or "CHINA CONNECT" in pname or "中國證券登記結算" in pname:
            sb_total += shares
        if pid == "C00019" or "HSBC" in pname or "滙豐" in pname or "匯豐" in pname:
            c19_total += shares
        if pid == "B01654" or "中國國際金融" in pname:
            b01_total += shares

    print(f"[OK] {csv_path.name}: date={snap_date}, sb={sb_total}, c19={c19_total}, b01={b01_total}")
    return {
        "date": snap_date,
        "southbound_shares": sb_total,
        "c00019_shares": c19_total,
        "b01654_shares": b01_total,
    }


def _load_old_series(paths: tuple[Path, ...]) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for p in paths:
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        tickers = data.get("tickers") if isinstance(data, dict) else None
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
                    out.setdefault(t, {})[d] = {
                        "date": d,
                        "southbound_shares": _parse_int(row.get("southbound_shares")),
                        "c00019_shares": _parse_int(row.get("c00019_shares")),
                        "b01654_shares": _parse_int(row.get("b01654_shares")),
                    }
    return out


def _rolling_sum(series: list[dict[str, Any]], key: str, window: int) -> int:
    vals = [r[key] for r in series[-window:] if r.get(key) is not None]
    return int(sum(vals)) if vals else 0


def build_summary(data_dir: Path, out_path: Path, tickers: tuple[str, ...]) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    old_map = _load_old_series((out_path, data_dir / "history_summary.json"))

    tickers_payload: dict[str, dict[str, Any]] = {}
    for raw_t in tickers:
        t = _norm_ticker(raw_t)
        by_date = dict(old_map.get(t, {}))

        for suffix in ("_prev.csv", "_daily.csv"):
            csv_file = data_dir / f"{t}{suffix}"
            if not csv_file.exists():
                continue
            mtime_date = dt.datetime.fromtimestamp(csv_file.stat().st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%d")
            snap = _extract_snapshot(csv_file, mtime_date)
            if snap:
                by_date[snap["date"]] = snap

        dates = sorted(by_date.keys())
        series: list[dict[str, Any]] = []
        prev = None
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

            series.append({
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
            })
            prev = cur

        tickers_payload[t] = {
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
        "tickers": tickers_payload,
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
    print("snapshot_days =", {k: v["snapshot_days"] for k, v in payload["tickers"].items()})


if __name__ == "__main__":
    main()
