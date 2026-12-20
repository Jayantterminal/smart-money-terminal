# smart-money-terminal (v22 — fortnightly sector accumulation)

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

## Data-integrity safeguards (v21)
- Bhavcopy rows are rejected when the session date does not match the requested NSE date, core OHLC/quantity fields are missing, OHLC bounds are invalid, delivery quantity exceeds traded quantity, or reported delivery percentage materially disagrees with the quantity-derived percentage.
- Duplicate symbol/session rows deterministically prefer EQ over BE.
- Snapshot CSVs are SHA-256 checked against `meta.json`; missing or changed files invalidate the entire snapshot.
- Signal version is v13 so prior-version signal history is not silently mixed with the hardened logic.

## Known limits
- Score thresholds (65 / 80), the 12% stop limit, 1.5 / 2.5 / 4R targets and the 10D Activity Score are **not back-tested**. NSE delivery data cannot identify the buyer as FII/DII or prove institutional accumulation.
- `data/signals_log.csv` may still hold old v11 rows. The Track record page treats the current engine's signals
  separately and says so until 15+ sessions exist.
- Only `daily_job.py` writes the signal log; the app is read-only.

## Outside data
`extdata.py` reads public pages/endpoints of Screener.in, TradingView and Tickertape for the stock you open. They are
unofficial and can change or block cloud servers; the app then shows only the links. Keep use light (it is cached).

## Fortnightly FPI sector buying (v22)
- NSDL sector-wise FPI workbooks are detected and parsed using **Equity net investment (INR crore)** only. Debt, USD, AUC/holdings and totals are not mixed into the flow signal.
- One workbook can contain multiple fortnight periods; all detected periods are saved together.
- Each upload merges into `data/fortnightly_flows.csv`. A re-upload replaces only the same `Fortnight + Sector + Kind`; all older periods remain.
- **Heavy buying · 3 consecutive fortnights** requires positive net equity FPI flow in each of the latest 3 consecutive periods, with no missing fortnight in between. Heavy means the 3-period total is at least ₹100 crore and in the top quartile among eligible sectors. This is a screening rule, not proof of institutional ownership or future returns.
- Fortnight end dates are checked for a 12–18 day interval; a larger gap breaks the sequence. With the supplied July and October files, saved dates are 15-Jul, 31-Jul, 30-Sep and 15-Oct 2026. The gap means **no 3-consecutive-fortnight signal can currently be confirmed**.
- The complete history CSV is downloadable from the Sectors page. Keep `data/fortnightly_flows.csv` in your Git repository or restore the downloaded CSV after a hosted-server reset; hosted local disk may not be permanent. The app no longer offers a delete-history control.
