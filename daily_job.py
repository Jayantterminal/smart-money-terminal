"""
daily_job.py - headless daily run (GitHub Actions / cron / manual)
v11 fixes:
  - re-entry stats computed BEFORE logging today's signals (and engine ignores same-day rows anyway)
  - Nifty snapshot cut at bhavcopy as-of date
  - deals-stale flag read before the screener frame is rebuilt
  - network helpers wrapped so one failing source can't kill the job
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import time as dtime, timedelta

import pandas as pd

import alt_data as A
import engine as E
import market as M

DATA = E.DATA_DIR
MIN_TURNOVER_CR = 5.0  # illiquid stocks filter


def notify_failure(msg: str) -> None:
    """Tell the owner on Telegram when the job breaks, so a silent miss can't happen."""
    token, chat = A.telegram_creds_from_env()
    if not (token and chat):
        return
    try:
        A.send_telegram_message(token, chat, A.html.escape("⚠️ Smart Money job: " + A.redact(msg, token)))
    except Exception:
        pass


def expected_session_date(now):
    """Latest weekday whose bhavcopy should be out (published ~18:45 IST onwards)."""
    d = now.date()
    if now.time() < dtime(18, 45):
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def fetch_with_wait(max_wait_min: int):
    """GitHub cron can fire before NSE publishes. Poll every 5 min up to max_wait_min.
    Holidays just fall through after the wait (the same-date guard stops a re-send)."""
    now = E.now_ist()
    expected = expected_session_date(now)
    waited = 0
    while True:
        hist, info = E.fetch_history(E.LONG_DAYS)
        got = hist.Date.max().date() if not hist.empty else None
        if got is not None and got >= expected:
            return hist, info
        if waited >= max_wait_min or E.now_ist().hour >= 23:
            return hist, info
        print(f"Latest bhavcopy {got} < expected {expected}; waiting 5 min ({waited}/{max_wait_min})")
        time.sleep(300)
        waited += 5


def _run() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--max-wait-min", type=int, default=45)
    args = ap.parse_args()
    os.makedirs(DATA, exist_ok=True)

    hist, info = fetch_with_wait(args.max_wait_min)
    if hist.empty:
        print("NSE data nahi mila:", info)
        notify_failure(f"NSE data nahi mila: {info}")
        return 1
    asof = pd.Timestamp(hist.Date.max())
    asof_s = f"{asof:%Y-%m-%d}"

    # ~1y history -> long-term stats (200DMA, 52W); the screener itself still uses the last 65 sessions
    hist_long = hist
    try:
        ls = E.compute_long_stats(hist_long)
        if ls.empty:
            ls = E.load_long_stats()
        else:
            E.save_long_stats(ls)
    except Exception as ex:
        print("Long stats failed:", A.redact(repr(ex), ""))
        ls = E.load_long_stats()
    last65 = sorted(hist_long.Date.unique())[-65:]
    hist = hist_long[hist_long.Date.isin(last65)].reset_index(drop=True)
    info = {**info, "long_days": int(hist_long.Date.nunique()), "days": int(hist.Date.nunique())}
    print(f"As-of {asof_s} | sessions {info['days']} | delivery coverage {info['delivery_cov']}% | "
          f"dropped {info['dropped']} | errors {info['errors']} | missing days {info.get('missing', 0)}")

    nifty_df = M.fetch_index("^NSEI", "2y")
    nifty_snap = M.snapshot(nifty_df, asof=asof)
    if not nifty_snap:
        print("Warning: Nifty data unavailable, using fallback")

    scr = E.compute_screener(hist, (), MIN_TURNOVER_CR, E.fetch_sector_map())
    if scr.empty:
        print("Screener empty")
        notify_failure("Screener empty - data check karo")
        return 1
    print(f"Screener: {len(scr)} stocks after min turnover ₹{MIN_TURNOVER_CR} Cr filter")
    sstats = dict(scr.attrs.get("stats", {}))
    print(f"Regime {sstats.get('regime')} (breadth>50DMA {sstats.get('breadth50')}%) | "
          f"last-day delivery coverage {sstats.get('last_day_delivery_cov')}% | gates {sstats.get('gate_counts')}")
    if not sstats.get("last_day_ok", True):
        notify_failure(f"Latest-day delivery data incomplete ({sstats.get('last_day_delivery_cov')}%) - "
                       "signals suppressed for today")

    try:
        deals = A.fetch_bulk_block_deals()
    except Exception as ex:
        print("Deals fetch failed:", ex)
        deals = pd.DataFrame()
    try:
        scr = A.enrich_screener(scr, hist, deals, nifty_df)
        scr = E.merge_long_stats(scr, ls)
    except Exception as ex:
        print("Enrich failed:", ex)
    stale_deals = bool(scr.attrs.get("stats", {}).get("deals_stale", False))

    outcomes = E.signal_outcomes(hist)
    scr = E.reentry_stats(scr, asof, outcomes)     # first: uses PREVIOUS days' log only
    n_logged = E.log_signals(scr, asof)            # then: log today's accumulation signals

    breadth = E.market_breadth(hist, scr, nifty_df, ls)

    n_acc = int(scr.Signal.isin(E.ACC_SIGNALS).sum())
    n_fresh = int(scr.Fresh.isin(E.FRESH_SET).sum())

    status = {
        "asof": asof_s,
        "run_at_ist": E.now_ist().strftime("%Y-%m-%d %H:%M"),
        "stocks": int(len(scr)),
        "accumulation": n_acc,
        "fresh": n_fresh,
        "logged": n_logged,
        "min_turnover_cr": MIN_TURNOVER_CR,
        "info": info,
        "deals_stale": stale_deals,
        "score_version": E.SCORE_VERSION,
        "regime": sstats.get("regime"),
        "last_day_delivery_cov": sstats.get("last_day_delivery_cov"),
        "new_signals": int(scr["New_Signal"].sum()) if "New_Signal" in scr.columns else None,
        "telegram": "skipped",
    }

    token, chat = A.telegram_creds_from_env()
    last_alert_fp = os.path.join(DATA, "last_alert.txt")
    last = open(last_alert_fp).read().strip() if os.path.exists(last_alert_fp) else ""
    if args.no_telegram or not token or not chat:
        status["telegram"] = "no creds / disabled"
    elif last == asof_s and not args.force:
        status["telegram"] = "already sent for this date"
    else:
        # "YYYY-MM-DD:n" = n chunks already delivered earlier -> resume, never duplicate
        start = 0
        if last.startswith(asof_s + ":") and not args.force:
            try:
                start = int(last.split(":")[1])
            except ValueError:
                start = 0
        msg = A.format_telegram_alert(scr, deals, breadth, f"{asof:%d %b %Y}",
                                      top_n=10, nifty=nifty_df, stale_deals=stale_deals)
        ok, why, n_sent = A.send_telegram_chunks(token, chat, msg, start)
        status["telegram"] = "sent" if ok else f"failed: {A.redact(why, token)}"
        if ok:
            with open(last_alert_fp, "w") as f:
                f.write(asof_s)
        elif n_sent > start:
            with open(last_alert_fp, "w") as f:
                f.write(f"{asof_s}:{n_sent}")

    with open(os.path.join(DATA, "last_run.json"), "w") as f:
        json.dump(status, f, indent=2, default=str)
    print(json.dumps(status, indent=2, default=str))
    return 0


def main() -> int:
    try:
        return _run()
    except Exception as ex:      # unexpected crash -> tell the owner, keep exit code non-zero
        print("FATAL:", A.redact(repr(ex), A.telegram_creds_from_env()[0]))
        notify_failure(f"crash: {ex!r}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
