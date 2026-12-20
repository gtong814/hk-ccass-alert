import csv
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UNIVERSE_FILE = DATA_DIR / "ggt_universe.csv"
SUMMARY_FILE = BASE_DIR / "history_summary.json"
STATE_FILE = DATA_DIR / "batch_cursor.json"

CORE_CODES = ["06693", "01177", "00697", "00700", "02318"]
BATCH_SIZE = 20

universe = []
if UNIVERSE_FILE.exists():
    with UNIVERSE_FILE.open("r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw = (row.get("code") or "").strip()
            digits = "".join(ch for ch in raw if ch.isdigit())
            if digits:
                code = digits.zfill(5)
                if code not in universe:
                    universe.append(code)

summary_tickers = {}
if SUMMARY_FILE.exists():
    try:
        data = json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
        summary_tickers = data.get("tickers") or {}
    except Exception:
        summary_tickers = {}

# 優先揀未有快照（snapshot_days == 0）嘅股份；如果全部都有快照，就按游標輪替
pending = [
    c for c in universe
    if c not in CORE_CODES and int((summary_tickers.get(c) or {}).get("snapshot_days", 0)) == 0
]

cursor = 0
if STATE_FILE.exists():
    try:
        cursor = int(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("cursor", 0))
    except Exception:
        cursor = 0

candidates = [c for c in universe if c not in CORE_CODES]
batch = []

if pending:
    batch = pending[:BATCH_SIZE]
elif candidates:
    n = len(candidates)
    for i in range(min(BATCH_SIZE, n)):
        batch.append(candidates[(cursor + i) % n])
    cursor = (cursor + len(batch)) % n
    STATE_FILE.write_text(json.dumps({"cursor": cursor}, ensure_ascii=False), encoding="utf-8")

merged = list(dict.fromkeys(CORE_CODES + batch))
print(",".join(merged))
