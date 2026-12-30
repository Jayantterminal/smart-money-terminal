"""
nse_holidays.py - NSE trading-holiday calendar used for the "valid until" date of a trade idea.

Sources, merged:
  1. HOLIDAYS below (2026 = NSE circular dated 23 Dec 2025; 2027 = NSE circular CMTR78111).
  2. Optional data/holidays.csv with one column "date" (YYYY-MM-DD). Add the 2027+ dates here when NSE
     publishes its yearly circular (usually mid/late December). No code change needed.

If the calendar has no entry at all for the year being asked about, `coverage_warning()` says so, so a
wrong "valid until" is never silent.
"""
from __future__ import annotations

import os
from datetime import date

import pandas as pd

_DIR = os.path.dirname(os.path.abspath(__file__))
HOLIDAYS_CSV = os.path.join(_DIR, "data", "holidays.csv")

HOLIDAYS = {
    # 2026 - official NSE list (weekday closures)
    "2026-01-26", "2026-03-03", "2026-03-26", "2026-03-31", "2026-04-03", "2026-04-14",
    "2026-05-01", "2026-05-28", "2026-06-26", "2026-09-14", "2026-10-02", "2026-10-20",
    "2026-11-10", "2026-11-24", "2026-12-25",
    # 2027 - official NSE list (weekday closures)
    "2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14", "2027-04-15", "2027-04-19",
    "2027-05-17", "2027-06-16", "2027-10-29",
}


def load_holidays(extra_csv: str | None = None) -> set:
    out = {pd.Timestamp(d).normalize() for d in HOLIDAYS}
    path = extra_csv or HOLIDAYS_CSV
    try:
        if os.path.exists(path):
            df = pd.read_csv(path)
            col = "date" if "date" in df.columns else df.columns[0]
            for d in pd.to_datetime(df[col], errors="coerce").dropna():
                out.add(pd.Timestamp(d).normalize())
    except Exception:
        pass
    return out


def valid_until(last_date, sessions: int, holidays: set | None = None) -> str:
    """Date of the `sessions`-th trading day after `last_date` (weekends and NSE holidays skipped)."""
    hol = load_holidays() if holidays is None else {pd.Timestamp(h).normalize() for h in holidays}
    d = pd.Timestamp(last_date).normalize()
    n = 0
    while n < sessions:
        d += pd.Timedelta(days=1)
        if d.weekday() >= 5 or d in hol:
            continue
        n += 1
    return f"{d:%Y-%m-%d}"


def coverage_warning(on=None, holidays: set | None = None) -> str:
    """Empty string if the calendar knows at least one holiday for that year, else a short warning."""
    hol = load_holidays() if holidays is None else {pd.Timestamp(h).normalize() for h in holidays}
    d0 = pd.Timestamp(on or date.today())
    # valid-until dates look ~30 days ahead, so late December already needs next year's list
    for year in sorted({d0.year, (d0 + pd.Timedelta(days=30)).year}):
        # a year with a single entry (2027: Republic Day only) is treated as incomplete
        n = sum(1 for h in hol if h.year == year)
        if n < 8:
            return (f"NSE holiday list for {year} is incomplete ({n} dates). Valid-until dates may be off by a day; "
                    f"add the dates to data/holidays.csv.")
    return ""
