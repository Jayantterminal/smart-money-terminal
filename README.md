# smart-money-terminal (v19)

End-of-day NSE accumulation screener: delivery-based signals, trade plans, sector rotation, signal replay.
Analysis tool only, not investment advice.

## What the app has
- **Screens** - tap a card (Actionable Today, Strong Accumulation, Fresh Delivery Spike, ...). Categories: Buy ready /
  Momentum (10D) / Avoid-wait. Tables show company, price vs entry zone, stop, risk %, R:R, signal age, fresh/re-entry
  flags and a one-line "why this tier".
- **Sectors** - rotation map + table; tap a sector to list its stocks.
- **Stock** - trade plan, position-size calculator, why it is flagged, chart, links to TradingView / Screener.in / Tickertape,
  and an outside view (Screener.in ratios and pros/cons, TradingView technical rating). Tap anywhere on a table row to open it.
- **Market** - Breadth, Deals, Track record (signal replay).

Search, navigation and the page's own controls sit in one bar at the top.

## How data flows
```
daily_job.py (GitHub Action, evening)  ->  data/signals_log.csv, data/last_run.json, data/snapshot/*
app.py                                 ->  only READS those files (loads in about a second)
```
If `data/snapshot/` is missing the app falls back to a slow live NSE download and says so in "Data notes".
Set `SMT_LIVE=1` to force the live path.

## Setup
1. `pip install -r requirements.txt` (Streamlit is pinned; see the note in the file before upgrading).
2. Run once: `python daily_job.py --no-telegram`, then `streamlit run app.py`.
3. Deploy: copy `deploy/daily.yml.example` to `.github/workflows/daily.yml`. It must commit the whole `data/` folder.
4. Optional secrets: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` (alerts), `APP_PASSWORD` or, better,
   `APP_PASSWORD_HASH` (create with `python make_password_hash.py`). Five wrong passwords lock the gate for 30 s,
   doubling on each further miss.

## Scheduling
GitHub starts scheduled jobs late, sometimes by over an hour. The example workflow has two cron entries and the job
sends the Telegram alert only once per day. If the app shows "daily job ran after midnight", move the cron earlier.

## Theme
The app also clears a saved Dark/Light browser choice once per session and reloads (a saved choice overrides the config).
Tables are drawn on a canvas and take colours only from the Streamlit theme. `.streamlit/config.toml` sets the light palette, and the table cells also carry explicit white backgrounds, so tables stay
readable even if a browser remembers "Dark". The config file must sit next to `app.py` as `.streamlit/config.toml`.

## NSE holidays
"Valid until" skips weekends and the holidays in `nse_holidays.py`. 2026 is complete. When NSE publishes the next
year's list, add the dates to `data/holidays.csv` (one column named `date`, format YYYY-MM-DD). The app warns when a
year looks incomplete.

## Tests
`python -m pytest tests -q` - synthetic data only, no network. They cover the engine plan rules, tier explanations,
holidays, snapshot save/load, the full daily job, helpers (formatting, position size, password, lockout), and run
`app.py` page by page against a fake Streamlit (this catches Python errors, not visual problems).

## Known limits
- Score thresholds (65 / 80), the 12% stop limit, 1.5 / 2.5 / 4R targets and the 10D Activity Score are **not back-tested**.
- `data/signals_log.csv` may still hold old v11 rows. The Track record page treats the current engine's signals
  separately and says so until 15+ sessions exist.
- Only `daily_job.py` writes the signal log; the app is read-only.

## Outside data
`extdata.py` reads public pages/endpoints of Screener.in, TradingView and Tickertape for the stock you open. They are
unofficial and can change or block cloud servers; the app then shows only the links. Keep use light (it is cached).

## Sector rotation from the NSE fortnightly Excel (v20)
Sectors page -> *Upload NSE fortnightly sector data*. The NSDL FPI sector-wise report is recognised automatically (pick the
category, default Equity, and press **Save to history**); any other simple table lets you confirm the sector column / value
column / fortnight date first. Do this every fortnight; the rotation (and the "Leading Sectors" screen) is
rebuilt from all saved fortnights. The history lives in `data/fortnightly_flows.csv`: download it from the same box now and
then (or commit it to the repo) because a hosted server's disk is not permanent. Uploading that CSV restores it.

## Project layout (v26)

```
app.py                 Streamlit app (pages: Screens, Sectors, Stock, Market)
ui_theme.py            the one stylesheet            version.py   version + disclaimer
engine.py              scoring, trade plan, signal log (incl. gap detection / backfill)
daily_job.py           daily fetch -> snapshot + signal log + Telegram (run by GitHub Actions)
fortnightly.py         NSDL fortnightly FPI Excel -> sector rotation
footprint.py           big-money footprints, sector drill-down, continuous-buying sectors
extdata.py alt_data.py market.py nse_holidays.py snapshot.py ui_utils.py
.streamlit/config.toml theme (light, font 17, table header colours)
.github/workflows/     bhavcopy.yml (daily job)   tests.yml (tests on every push)
data/                  signals_log.csv, deals_log.csv (auto), fortnightly_flows.csv, holidays.csv, universe.csv (auto), snapshot/ (auto)
tests/                 pytest suite  ·  docs/  old audit notes  ·  DEPLOY_CHECK.md  upload checklist
```

Run the tests: `pip install -r requirements-dev.txt && python -m pytest -q`.
`requirements-lock.txt` lists the exact versions this release was tested with.
