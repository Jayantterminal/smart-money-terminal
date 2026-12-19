# Review of part7 - what was wrong, what was fixed

## Data / logic (real bugs)
1. data/signals_log.csv: 18,392 rows, ALL tagged v11, ~370-520 signals per day (31% of universe). Engine v12 allows 10-25/day.
   last_run.json says 375 accumulation. So the data folder was produced by the OLD engine -> run the workflow once. (NOT fixed in code: needs a live run.)
2. compute_10d_bhavcopy: 3D/5D/10D returns were 2/4/9-session returns. FIXED.
3. Header market regime (app) != regime used to build signals (engine). FIXED (engine regime shown).
4. Outdated warning text (10/20/35% targets) shown on wide-range stocks. FIXED.
5. Track record page silently empty (current_only=True but no v12 rows). FIXED (fallback + explicit note).
6. "Trades per Rs Cr: low = institutional" claim had no basis. REMOVED.
7. Hard-coded personal default (BAJAJHFL). FIXED.

## UX
8. Cards existed but sat under 8 KPI boxes, a sidebar with 3 controls + Telegram form, and 49-column tables.
9. Custom Screen: 12 filters. 10D page: 4 number inputs + 4 operator rows. REMOVED -> preset cards.
10. Same row could not be reopened. FIXED.
11. Hinglish mixed into labels and warnings. Now plain professional English.

## Still open (needs your decision / live data)
- Thresholds (65/80 score, 12% stop cap, 1.5/2.5/4R) are reasoned defaults, not backtested.
- Bulk/block deals use a plain requests.get (no warmed session); fine for nsearchives today, but may need the session if NSE tightens.
- Outcome replay sample is tiny until v12 signals accumulate (~15+ sessions).
