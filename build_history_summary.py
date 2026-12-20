name: HK GGT CCASS Monitor

on:
  schedule:
    - cron: "30 10 * * 1-5" # 18:30 HKT (UTC+8)
  workflow_dispatch: {}

concurrency:
  group: hk-ccass-alert-main
  cancel-in-progress: false

permissions:
  contents: write

jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Update GGT universe
        continue-on-error: true
        run: python update_ggt_universe.py

      - name: Fetch CCASS (funnel)
        env:
          STOCK_CODES: "06693","01177","00697"
          SCAN_MODE: "funnel"
          MAX_STOCKS: "500"
          MAX_WORKERS: "4"
          SAVE_FULL_HISTORY: "0"
        run: python fetch_ccass.py

      - name: Build history summary
        run: |
          TICKERS=""
          if [ -f scripts/load_ggt_tickers.py ]; then
            TICKERS=$(python scripts/load_ggt_tickers.py || true)
          fi
          if [ -n "$TICKERS" ]; then
            python build_history_summary.py --data-dir data --out history_summary.json --tickers $TICKERS
          else
            python build_history_summary.py --data-dir data --out history_summary.json --tickers 06693 01177 00697
          fi

      - name: Run CCASS alerts
        env:
          MAX_STOCKS: "500"
          ONLY_ALERTS: "1"
          WRITE_PER_STOCK_REPORTS: "0"
        run: python ccass_alert.py

      - name: Commit & push updates
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add -A
          if git diff --staged --quiet; then
            echo "No changes to commit"
            exit 0
          fi
          git commit -m "Update GGT 500 universe & CCASS dashboard"
          git pull --rebase --autostash origin main
          git push
