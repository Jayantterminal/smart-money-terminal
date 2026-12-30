# Upload kaise karein (v37)

1. GitHub ka "upload files" box `.github` aur `.streamlit` folder chhod deta hai. Un files ko
   "Add file > Create new file" se banao, naam me poora path likho (jaise `.github/workflows/bhavcopy.yml`), phir paste karo.
2. `data/` folder ko apni repo me REPLACE MAT karo, usme aapka naya data hai.
3. In files ko repo se delete karo (purani duplicate copies):
   root ki: test_*.py, conftest.py, st_stub.py, fpi_*.xlsx, signals_log.csv, long_stats.csv, fortnightly_flows.csv,
   fortnightly_import_audit.md, last_alert.txt, last_run.json, config.toml, download, bhavcopy.yml, daily.yml.example,
   AUDIT_REPORT.txt, REVIEW_v15.md, DATA_QUALITY_AUDIT.md
   aur folders: deploy/, __pycache__/
   (`.github/workflows/daily.yml` bana rakha ho to use bhi delete karo.)
4. Upload ke baad: GitHub > Actions > "Daily NSE Data Fetch & Telegram Alert" > Run workflow. Tabhi OYO aur naya data aayega.
