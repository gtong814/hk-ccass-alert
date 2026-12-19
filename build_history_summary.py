from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

import pandas as pd

DEFAULT_CSV_PATH = Path("data/ccass_history.csv")
DEFAULT_OUT_PATH = Path("history_summary.json")
DEFAULT_TICKERS = ("06693", "01177", "00697")

SHARE_ALIASES: dict[str, tuple[str, ...]] = {
    "southbound_shares": ("southbound_shares", "sb_shares", "southbound_total"),
    "c00019_shares": ("c00019_shares", "hsbc_shares", "c00019"),
    "b01654_shares": ("b01654_shares", "b01654"),
}


def _resolve_column(df: pd.DataFrame, target: str) -> str | None:
    lower_map = {c.strip().lower(): c for c in df.columns}
    for alias in SHARE_ALIASES[target]:
        if alias in lower_map:
            return lower_map[alias]
    return None


def _normalize_ticker(value: Any) -> str:
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return digits.zfill(5) if digits else str(value).strip().upper()


def _load_history_df(csv_path: Path, raw_url: str | None = None) -> pd.DataFrame:
    if csv_path.exists():
        return pd.read_csv(csv_path)

    if raw_url:
        try:
            with urlopen(raw_url, timeout=20) as resp:
                return pd.read_csv(resp)
        except (URLError, TimeoutError, OSError) as exc:
            raise FileNotFoundError(
                f"Local CSV missing at '{csv_path}' and raw URL fetch failed ({raw_url}): {exc}"
            ) from exc

    raise FileNotFoundError(
        f"Missing CCASS history CSV at '{csv_path}'. "
        "Run CCASS fetch first or pass --raw-url to pull from GitHub."
    )


def _rolling_flow_sum(series: list[dict[str, Any]], key: str, window: int) -> int:
    values = [row[key] for row in series[-window:] if row[key] is not None]
    return int(sum(values)) if values else 0


def build_summary(
    csv_path: Path = DEFAULT_CSV_PATH,
    out_path: Path = DEFAULT_OUT_PATH,
    tickers: tuple[str, ...] = DEFAULT_TICKERS,
    raw_url: str | None = None,
) -> dict[str, Any]:
    df = _load_history_df(csv_path, raw_url=raw_url)
    col_map = {c.strip().lower(): c for c in df.columns}

    ticker_col = col_map.get("ticker") or col_map.get("code") or col_map.get("symbol")
    date_col = col_map.get("date") or col_map.get("snapshot_date")
    if not ticker_col or not date_col:
        raise ValueError(f"CSV must contain ticker and date columns. Found: {list(df.columns)}")

    sb_col = _resolve_column(df, "southbound_shares")
    c19_col = _resolve_column(df, "c00019_shares")
    b01_col = _resolve_column(df, "b01654_shares")

    if not sb_col or not c19_col:
        raise ValueError(
            "CSV missing required share columns (need southbound_shares and c00019_shares "
            f"or aliases). Found: {list(df.columns)}"
        )

    work = pd.DataFrame({
        "ticker": df[ticker_col].map(_normalize_ticker),
        "date": pd.to_datetime(df[date_col], errors="coerce").dt.strftime("%Y-%m-%d"),
        "southbound_shares": pd.to_numeric(df[sb_col], errors="coerce"),
        "c00019_shares": pd.to_numeric(df[c19_col], errors="coerce"),
        "b01654_shares": pd.to_numeric(df[b01_col], errors="coerce") if b01_col else 0,
    })

    work = work.dropna(subset=["date", "southbound_shares", "c00019_shares"]).copy()
    for col in ("southbound_shares", "c00019_shares", "b01654_shares"):
        work[col] = work[col].fillna(0).round().astype("int64")

    work = (
        work.sort_values(["ticker", "date"])
        .drop_duplicates(subset=["ticker", "date"], keep="last")
        .reset_index(drop=True)
    )

    tracked = {_normalize_ticker(t) for t in tickers} | set(work["ticker"].unique())
    tickers_payload: dict[str, dict[str, Any]] = {}

    for ticker in sorted(tracked):
        grp = work[work["ticker"] == ticker].sort_values("date").reset_index(drop=True)
        series: list[dict[str, Any]] = []
        prev_sb: int | None = None
        prev_c19: int | None = None
        prev_b01: int | None = None

        for idx, row in grp.iterrows():
            sb = int(row["southbound_shares"])
            c19 = int(row["c00019_shares"])
            b01 = int(row["b01654_shares"])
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
                "date": str(row["date"]),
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
            "sb_5d": _rolling_flow_sum(series, "southbound_flow", 5),
            "sb_20d": _rolling_flow_sum(series, "southbound_flow", 20),
            "c19_5d": _rolling_flow_sum(series, "c00019_flow", 5),
            "c19_20d": _rolling_flow_sum(series, "c00019_flow", 20),
            "b01_5d": _rolling_flow_sum(series, "b01654_flow", 5),
            "b01_20d": _rolling_flow_sum(series, "b01654_flow", 20),
            "series": series,
        }

    payload: dict[str, Any] = {
        "generated_at": pd.Timestamp.utcnow().isoformat(),
        "source_csv": str(csv_path),
        "tickers": tickers_payload,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build history_summary.json from CCASS CSV.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV_PATH, help="Input CSV path")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH, help="Output JSON path")
    parser.add_argument(
        "--raw-url",
        type=str,
        default=None,
        help="Optional GitHub raw CSV fallback URL when local CSV is absent",
    )
    parser.add_argument(
        "--tickers",
        nargs="*",
        default=list(DEFAULT_TICKERS),
        help="Tickers to ensure exist in output summary",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    payload = build_summary(
        csv_path=args.csv,
        out_path=args.out,
        tickers=tuple(args.tickers),
        raw_url=args.raw_url,
    )
    counts = {k: v["snapshot_days"] for k, v in payload["tickers"].items()}
    print(f"Wrote {args.out} | snapshot_days={counts}")


if __name__ == "__main__":
    main()
