## v21 - NSDL fortnightly file understood, two bugs fixed
- **Your NSDL file is read directly** (`fortnightly.parse_nsdl`). Layout verified on the five real files (Jul 31, Sep 15,
  Sep 30, Oct 15, Oct 31): each file holds AUC at the start, net investment of the two fortnights, and AUC at the end, in
  INR Cr and USD Mn. The app takes the INR half, lets you pick the instrument category (default **Equity**; Total, Debt,
  Mutual Funds... also available) and saves 2 fortnights of flows + 2 AUC readings per file. Sector sums were checked against
  the file's own Grand Total row for every block. Overlapping files (Sep 15 appears in the Sep 15 and Sep 30 files) agree, and
  a re-upload replaces, never doubles. **Sovereign** and **Others** are not stock sectors and are left out.
- **Rotation is scaled by AUC**: flow as % of the sector's AUC at the start of the fortnight, so a big sector no longer looks
  "Leading" just because it is big. Quadrant, chart and ranking use the % when AUC is available (₹ Cr shown beside it).
- Sector names: matching now runs from this app's sectors to the uploaded ones, so "Metals" and "Mining" both belong to
  "Metals & Mining", FMCG / Automobile / Pharmaceuticals / Cement / Retail find their NSDL group. Clicking a sector lists all its stocks.
- **Fixed: "Save to history" crashed** (`StreamlitWidgetAlreadyInstantiatedError`: the source switch was written after its
  widget existed). It now goes through a pending key applied before the widget. Covered by a real-Streamlit test that clicks the button.
- **Fixed: 1M / 10D returns in the momentum tables ignored splits and bonuses**, so a 2-for-1 split showed about -50%. The
  10-day table now back-adjusts like the screener does.
- Market cap: when the source is down the app waits 10 minutes before asking again (it used to ask on every click) and tells you.
- `xlrd` added so old `.xls` files can be read. The five sample files are kept in `tests/data/` for regression tests.

## v20 - readable text, direct Tickertape, 1M + market cap, Excel-driven sector rotation
**Readability**
- The black boxes in the stock window (new-listing / wide-range / "No valid trade plan" notices) were Streamlit alert
  widgets whose background followed the browser theme while the text stayed black. All notices are now our own
  `.co` callouts with a fixed light background and black text (`c_note / c_warn / c_ok / c_bad` in `app.py`). The few
  `st.error` calls left (fatal errors only) also get a forced light background in the CSS.
- Charts: `st.plotly_chart(theme=None)` plus `style_fig()` - Streamlit's own plotly theme was washing the titles and axis
  labels out (e.g. "Weekly net delivery buying"). Titles, ticks and axis names are black and larger.
- `baseFontSize = 17` in `.streamlit/config.toml`: bigger text everywhere, including the canvas tables ("Earlier signals",
  "Last 14 sessions"). Captions are darker and larger.
**Links**
- Tickertape: the lookup retries once and also tries the plain-letters symbol. When it still fails, the button goes
  through DuckDuckGo's "first result" redirect (leading backslash), so it lands on the Tickertape page and not on a
  Google results page. The button is always just "Tickertape".
**Momentum tables**
- New columns: **1M %** right after 10D % (`Ret_1M`, 21 sessions; blank for stocks with less history) and **Market cap**
  (`MCap_Cr`, Rs Cr) after Price. Market cap comes from the public TradingView scanner (`extdata.fetch_market_caps`), fetched
  by `daily_job.py` into the snapshot; if the snapshot lacks it the app fetches it (cached 1 hour). If the source is
  unreachable the column is left out; nothing breaks.
**Sector rotation from your Excel (`fortnightly.py`)**
- Sectors page: new switch *Fortnightly Excel / Delivery data*, and an upload box. Upload the NSE fortnightly sector file
  each fortnight; the app guesses the header row, sector column, value column and fortnight date, shows a preview, and
  saves it to `data/fortnightly_flows.csv`. Rotation = latest fortnight's net flow (x) vs its change from the previous
  fortnight (y) -> Leading / Improving / Weakening / Lagging. Files with one column per fortnight, and files that hold
  total holdings instead of flows (flow = change between fortnights), are handled. Re-uploading a fortnight replaces it.
- The "Leading Sectors" screen uses the same source and says which one in its description. Sector names in the Excel are
  matched to this app's sector names (aliases + close spelling); unmatched names are listed.
- The history can be downloaded and restored by uploading that CSV (the server disk can be wiped on a restart).
- New dependency: `openpyxl` (reads .xlsx). Old .xls files: save as .xlsx first.
**Tests**: `tests/test_fortnightly.py`, and `tests/test_app_real_streamlit.py` runs every page in the real Streamlit
(skipped when Streamlit is not installed).

## v19 - tap anywhere, nothing hidden, outside data
- Tables use cell selection: a tap on ANY cell of a row opens the stock. The checkbox column is gone.
- No expanders or dropdown sections anywhere: data notes, position size, full delivery data, insider trades and
  "Method and limits" are always visible. (The search box and stock picker are real selectors and stay.)
- Stock window is forced light (it was dark navy when the browser had saved a Dark theme). The app also forgets a saved
  Dark/Light browser choice once per browser session and reloads, so `config.toml` applies. The extra `[theme.light]` /
  `[theme.dark]` tables from v18 are removed (they did not take effect).
- New "Outside view" block in the stock window (`extdata.py`): Screener.in ratios with its pros/cons, TradingView
  technical rating / RSI / ADX / 50 and 200-day averages, and a Tickertape link (found through Tickertape's search; falls
  back to a search link). One request per site when a stock is opened, cached 6 hours, silent fallback to plain links.

## v18 - speed, trust, readability
**Data**
- The app reads a snapshot written by `daily_job.py` (`data/snapshot/*`, see `snapshot.py`) instead of downloading and
  recomputing 65 days of NSE data on every cold start. Half-written or mismatched snapshots are rejected; the old live
  path remains as a fallback. The job also still works if writing the snapshot fails.
- Track record: current-engine signals are shown separately; a banner counts the sessions logged (15 needed). Older
  engine signals only on request.
- "Valid until" skips NSE holidays (`nse_holidays.py`, optional `data/holidays.csv`); warns when a year is incomplete.
- Sector and company names come from Nifty 500 + Total Market + Microcap/Smallcap 250 lists and are cached in
  `data/universe.csv`, so a blocked server no longer turns every sector into "Unknown".
- Telegram: if Telegram rejects the HTML, that chunk is resent as plain text. (HTML mode itself stays; text is escaped.)
**UI**
- Tables: company name, signal age, risk %, R:R, fresh, re-entry, "why this tier" (e.g. "Not Strong: 2/4 buy weeks"),
  comma-formatted prices, green/red change and signal colours, row-fit height, explicit white cells (readable in any theme).
- `config.toml` sets the light palette for both the light and dark themes. A warning shows if the dark theme is still active.
- Search, navigation, category pills and "All screens" share one compact bar. Four cards per row.
- Stock detail: TradingView and Screener.in links, trade-plan status line, position-size calculator (restored),
  plain-English reasons when no plan exists.
- 10D screens state their filters (price >= 100, turnover >= 10 Cr); a "Method and limits" box lists every threshold
  and says plainly that they are not back-tested.
**Maintenance**
- Streamlit pinned to 1.68.0 (+ jinja2). Tests added (`tests/`, 55 cases). README rewritten.
- Remaining Hinglish text in engine plan messages and Telegram changed to English.
- Password: optional PBKDF2 hash (`APP_PASSWORD_HASH`), constant-time compare, escalating lockout.
**Not changed / limits**
- The row-selection checkbox column cannot be hidden in Streamlit's native table; removing it would also remove tap-to-open.
- Telegram timing depends on the GitHub cron; see README "Scheduling".

## v17 - theme fix
- Works on latest Streamlit widgets (search, tabs, pills), header no longer covers the title. Light theme needs .streamlit/config.toml.

## v16 - theme
- One light theme: white + light orange, black text, full width.

## v14 - UI simplification (app.py only, engine untouched)

- Screener is now preset cards (Actionable Today, Strong Accumulation, Fresh Delivery Spike, Leading Sectors Only,
  Re-entry Setups, Bulk/Block Buyers, Saare Accumulation, Avoid List) with live counts. One tap opens the list;
  "Aur filter lagao" holds 3 optional tweaks. All old filters live under "Custom Screen (expert)".
- Override bug fixed: in Custom Screen every filter is AND-ed. Before, picking Fresh silently ignored Signal,
  "Sirf Accumulation" and the delivery preset. Search now says it bypasses screens. Default delivery preset = Off.
- Navigation: 9 tabs -> 5 (Screens, Sectors, Stock, Alerts, More). Stock = Plan/Compare, More = 10D, Bulk/Block, Breadth, Sizing.
- Data Health now also checks delivery coverage (>=85%) and data age (<=4 days), not just fetch errors.
- 10D tab variable renamed (min_turn10) so it no longer shadows the sidebar min_turn.
- yfinance capped (<2). Workflow no longer hides a failed `git pull --rebase` (|| true removed).
- Tested with synthetic data (all screens + nav open without errors). Not yet run against live NSE data.

## v12 - Part C: outcome dashboard / logging

- Outcome replay rewritten (engine.outcome_dashboard / outcome_summary): entry must really trigger (limit if entry <=
  signal price, else stop-buy) within the validity window, else "No entry"; gap fills at the open; SL checked before
  T1; time-stop after 15 sessions; costs (0.30%) + stop slippage (0.20%) deducted; Nifty benchmark and alpha.
- Splits/bonus after a signal rescale the logged entry/SL/targets (raw history is used, no false SL hits).
- T1, T2 and T3 are all tracked. signal_outcomes() (the "SL hit earlier" flag) uses the same simulator.
- One trade per episode (consecutive-day re-logs are not independent samples). Summary shows closed stats and open
  mark-to-market separately, expectancy = win% x avg win - loss% x avg loss (and in R), profit factor, sample-size warning.
- 7D/30D/90D windows replaced by cohort-by-month table. Outcome table is cached (no nested iterrows, no re-run per click).
- Signal log: old non-accumulation rows purged (889 in shipped file), `ver` stored (old rows = v11), and the log now
  keeps stage, setup, fresh, regime, entry zone, valid_until, rr_net, atr, flow, rs, signal_age, sector etc.
- The app is read-only for the log; only daily_job.py writes it (fixes the cached-load side effect and the
  app-log vs GitHub-log divergence on ephemeral disk).

## v12 - Part B: trade plan

- Stop = wider of (structure break, entry - 2 ATR14), floor 2.5%; plan rejected if risk > 12% (no more 10% cap).
- Targets = 1.5R / 2.5R / 4R; T1 pulled down to the nearest significant swing high when closer (plan rejected if
  that resistance leaves < 1.2R). Old fixed 10/20/35% and 30/45/60% caps removed.
- RR_Net = reward:risk to T1 after 0.30% costs and 0.20% stop slippage; needs >= 1.2.
- Entry always sits inside its own zone. Breakdown and wide-range (>40%) stocks get no plan (Plan_Valid=False,
  Plan_Fail says why). Actionable = valid plan + price inside entry zone + accumulation signal.
- New columns: ATR_Pct, RR_T1, RR_Net, Resistance, Plan_Valid, Plan_Fail, Actionable, Valid_Until (5 sessions),
  Time_Stop_Days (15).
- Position sizing: basis = current price (default) or plan entry; per-position cap; portfolio-risk limit;
  R:R < 1 error / < 1.5 warning; warning when plan is invalid or not actionable.
- Telegram: only Actionable picks in the main list; other signals listed as "entry ka wait".
- Not done here: sector concentration (needs a positions list) and signal expiry/time-stop enforcement in the
  outcome tracker (Part C).

## v12 - Part A: strict signals

- Score rebuilt: no free points. 60 pts delivery-based, 30 pts independent price/setup, 10 pts activity.
- Accumulation needs score >= 65 (Strong >= 80) AND all hard gates; +10 bar and no Strong in a bearish market.
- Daily cap: top ~2.5% of universe by score, min 10 / max 25 slots. Signal_Rank, Signal_Age, New_Signal added.
- Delivery: missing = NaN (not 0), market-wide delivery factor removes rebalance/expiry/quarter-end days,
  winsorised baseline (3x median), delivered VALUE based, low-volume days ignored, up/down day needs >0.5% move.
- Gates (see Gate_Fail column): history, no_delivery, last_day_data, turnover>=10Cr, delivered value>=2Cr,
  price>=20, trades>=1000, low volume today, circuit, breakdown, falling knife, below 50DMA (and 200DMA when
  long_stats exists), lagging market, no price confirmation, optional data/exclusions.csv (ASM/GSM/F&O ban).
- Buy_Weeks counts only weeks with >=3 sessions. Fresh triggers need price direction. Ret_3M = NaN when <63 sessions.
- Signal log now stores `ver`; Signal_Age ignores older-version rows.
- Thresholds are reasoned defaults, NOT backtest-calibrated.

# Changelog

## v15 - clean UI + data fixes (Tools page removed; card click made reliable; Re-entry limited to live signals)
- UI rebuilt: no sidebar, 5 sections (Screens / Sectors / Stock / Market / Tools), NSE-style preset cards, fixed 9-10 column tables,
  stock detail = plan + reasons + chart, everything else inside one "Full delivery data" expander.
- Removed: Custom Screen (12 filters), 10D numeric-operator forms, sidebar universe/turnover/watchlist controls, 8 KPI boxes.
  10D scanner is now four preset cards (Volume Surge, Rising Delivery, Steady Climbers, Top Activity Score).
- FIX engine.compute_10d_bhavcopy: "3D / 5D / 10D" returns were really 2 / 4 / 9-session returns (off by one). Now uses 11 closes.
- FIX header regime: app computed its own regime (incl. one-day FII flow) that could disagree with the regime the engine used
  for signals. Header now shows the engine's regime.
- FIX stale text: warnings still said targets were 10/20/35% based; v12+ targets are R-multiples and wide-range stocks get no plan.
- FIX: tapping the same table row twice never reopened the stock; selection now resets after every open.
- FIX: hard-coded default stock (BAJAJHFL) in Stock Plan / Compare replaced by the top-scored stock.
- FIX: HTML in KPI chips is now escaped.
- Track record no longer renders blank when the log has no current-version rows; it falls back and says so.
- Nifty history fetched once (cached) instead of twice.


## Part 3 - data layer
- BE / trade-to-trade series (and EQ<->BE flips) excluded from screener + 10D scanner (forced ~100% delivery = fake signals)
- Liquidity filter uses NSE-reported TURNOVER_LACS (fallback qty x close)
- Bhavcopy fetch: retry + backoff, min-row validation, no caching of partial same-day files, holiday negative cache
- OHLC/delivery validation layer (high<low, close outside range, delivery>volume, delivery%>100) -> `info["invalid"]`
- ~1y history in the Action (cached .nse_cache) -> `data/long_stats.csv` (200DMA, 52W); 200DMA breadth now works
- Screener columns: vs 200DMA, From 52W high

## Part 2 - Telegram / job reliability
- Resumable Telegram chunks (no duplicates on partial failure), failure alert on Telegram, late-bhavcopy retry (45 min)

## Part 1 - security / ops
- Bot token redaction, no --force in workflow, concurrency group, commit only on success, .gitignore, pinned bounds, APP_PASSWORD gate, masked chat id

## v22
- `.streamlit/config.toml`: light theme + `baseFontSize = 17` restored (repo had the old dark file; the light one sat in a root `config.toml` that Streamlit ignores). Root file removed.
- `data/fortnightly_flows.csv`: full history from all 5 NSDL files (7 fortnights, flow + AUC) instead of 4 fortnights.
- Removed committed `__pycache__`.

## v23
- Fortnightly upload accepts several files at once (NSDL reports / history CSV), one preview, one Save.
- Stock window: the TradingView / Screener / Tickertape buttons were black-on-black; now light orange with black text.
- Tables: header colour set in `.streamlit/config.toml` (was black with faint text); small tables (e.g. "Last 14 sessions") now fit their content instead of spreading across the screen.
- Priority chip (Watch / extended, High priority, ...) is colour-coded and has a hover explanation.
- New screen "Pullback Setups" (Buy ready): accumulation, down over 1 week, up over 1 month, price not above entry zone.

## v24
- app.py applies the light theme in code as a backup when `.streamlit/config.toml` is wrong or missing.
- DEPLOY_CHECK.md: the GitHub web upload had flattened the folders (config / workflow / tests / data at repo root).

## v25
- Holiday warning now looks 30 days ahead (shows from late Dec that the 2027 list is incomplete). `data/holidays.csv` template added (header `date`).

## v26
- Signal log: `log_gaps()` finds sessions the daily job missed; `backfill_signal_log()` rebuilds up to 5 of them per run (reported in `last_run.json`: `log_backfilled`, `log_gaps_left`).
- CSS moved to `ui_theme.py`; `version.py` holds the version and the disclaimer; footer shows both.
- CI: `.github/workflows/tests.yml` runs the tests on every push. `requirements-dev.txt`, `requirements-lock.txt` added.
- Old audit notes moved to `docs/`.

## v27 - big-money footprints
- `footprint.py`: per stock, six fast signals (net delivered value on up days minus down days, volume 5D vs 20D, delivery above normal, bulk/block net buy 30D, insider net buy, 3+ buying weeks); the number of agreeing signals is the confidence. No quarterly data on purpose.
- Screens: new "Big money" category - Institutional Footprint, Bulk/Block Buying (30D), Quiet Accumulation (money in, price not run).
- Sectors: "Continuous FPI buying" (sectors with net-buy fortnights in a row; a missing report breaks a run) and a drill-down inside a sector: each stock's share of the sector's net delivery money, top-3 concentration, verdict (concentrated / broad / few names). Works for both rotation sources.
- Stock window: "Big-money footprint" chips.
- Daily job keeps its own deal history in `data/deals_log.csv` (NSE only publishes the latest day); it fills up from the first run of this version.

## v28
- Tables: Excel-style tick-box filter ("Filter" button above each table: Signal, Footprint, Quadrant, Sector, Verdict ...), All / None per column. Sorting stays.
- Sector rotation: the unreadable quadrant scatter is gone. FPI source = heatmap (sector x fortnight, green = buying, red = selling, % of AUC); delivery source = ranked bars.
- "Continuous FPI buying": full-width table, tap a row to open the sector (no extra dropdown), clean numbers.
- Stock page shows only the search box until a stock is chosen.
- Market > Indices: Nifty 50, Sensex, Bank Nifty, Next 50, Midcap, Smallcap and sector indices side by side (1D / 1W / 1M / 3M, vs Nifty, vs 50 DMA) with a cross-check per sector: index price, stock delivery flow, FPI quadrant -> "All agree: strong / weak / Mixed".
- Sector coverage: stocks missing from NSE's index lists get a (coarse) TradingView sector, stored in data/sector_extra.csv by the daily job; NSE's own industry always wins.
- FPI data older than 25 days now shows a warning; sectors under 0.5% of total AUC are tagged "Small" (their % of AUC is noisy).
- "Data notes" only on the Market page; no empty rows under short tables.

## v29 - FPI numbers you can verify
- Upload preview now says exactly what is read: instrument (Equity), currency (IN INR Cr., USD half ignored), the Excel column of every block (e.g. Net Investment Dec 01-15 = column AY) and checks the sector rows against the file's own Grand Total row.
- History stores `Source` for each number (file | block | currency | category | Excel cell, e.g. AY5) and `SavedAt`. `data/fortnightly_flows.csv` was rebuilt from the five files with sources.
- Tap a sector (rotation table or Continuous FPI buying): above its stocks you now get month-by-month and fortnight-by-fortnight FPI money (₹ Cr, % of AUC, AUC, buying run and running total, Excel cell).
- "Remove fortnight" is gone. A saved upload can be undone for 7 days ("Undo a recent upload"); older data is permanent.
