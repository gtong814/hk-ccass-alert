# hk-ccass-alert

HKEX CCASS daily holding & flow monitor for key seats (`B01654`, `C00019`, `B01224`, `A00003`, `A00004`) and retail proxies via GitHub Actions.

## Files
- `ccass_daily.csv`: Daily CCASS export
- `ccass_alert.py`: Seat change calculation & alert rules
- `latest_report.md`: Auto-generated latest report
- `.github/workflows/ccass_alert.yml`: Scheduled post-close run (HKT 18:30 / UTC 10:30, Mon–Fri)
