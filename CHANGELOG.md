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
