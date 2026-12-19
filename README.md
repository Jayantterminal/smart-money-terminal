# smart-money-terminal (v15)

Clean, preset-screen UI. No sidebar, no filter forms.

- **Screens** - tap a card (Actionable Today, Strong Accumulation, Fresh Delivery Spike, ...) to get a ready list.
  Categories: Buy ready / Momentum (10D) / Avoid-wait.
- **Sectors** - rotation map + table; tap a sector to list its stocks.
- **Stock** - trade plan, why it is flagged, chart; full delivery data is one expander away.
- **Market** - Breadth, Deals, Track record (signal replay).
- **Tools** - Position size, Compare, Telegram alerts.

Only `daily_job.py` writes `data/signals_log.csv`. The app is read-only.

**Important:** `data/signals_log.csv` shipped with v13 contains only `v11` rows (~370 signals/day). The v12+ engine caps
signals at 10-25/day. Run the GitHub Action once (workflow_dispatch) so new rows are written with the current engine;
until then the Track record page falls back to older-version signals and says so.
