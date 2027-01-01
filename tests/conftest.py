"""Shared fixtures: a synthetic bhavcopy-like history (no network, no real NSE data)."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

LAST_DAY = "2026-12-18"          # a Friday


def make_hist(n_days=80, n_sym=60, n_acc=6, seed=7, last_day=LAST_DAY):
    """Random-walk stocks. The first `n_acc` symbols (ACC00...) get rising delivery and a steady climb in the last
    ~25 sessions, which is what the engine is meant to flag."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end=last_day, periods=n_days)
    rows = []
    for i in range(n_sym):
        sym = f"ACC{i:02d}" if i < n_acc else f"STK{i:02d}"
        acc = i < n_acc
        price = float(rng.uniform(150, 1500))
        base_vol = float(rng.uniform(1.5e6, 6e6))
        for k, d in enumerate(days):
            late = k >= n_days - 25
            drift = (0.006 if (acc and late) else 0.0)
            ret = rng.normal(drift, 0.012)
            prev = price
            price = max(5.0, price * (1 + ret))
            hi = max(price, prev) * (1 + abs(rng.normal(0, 0.004)))
            lo = min(price, prev) * (1 - abs(rng.normal(0, 0.004)))
            op = prev * (1 + rng.normal(0, 0.003))
            hi, lo = max(hi, op, price), min(lo, op, price)
            vol = base_vol * rng.uniform(0.8, 1.2) * (1.6 if (acc and late) else 1.0)
            dper = float(np.clip(rng.normal(38, 4) + (14 if (acc and late and ret > 0) else 0), 15, 90))
            rows.append({
                "Date": d, "Symbol": sym, "SERIES": "EQ", "PREV_CLOSE": prev, "OPEN_PRICE": op,
                "HIGH_PRICE": hi, "LOW_PRICE": lo, "CLOSE_PRICE": price, "TTL_TRD_QNTY": vol,
                "DELIV_QTY": vol * dper / 100, "DELIV_PER": dper,
                "TURNOVER_LACS": vol * price / 1e5, "NO_OF_TRADES": vol / 40,
                "AVG_PRICE": (hi + lo) / 2, "LAST_PRICE": price,
            })
    return pd.DataFrame(rows)


@pytest.fixture(scope="session")
def hist():
    return make_hist()


@pytest.fixture()
def tmp_data(tmp_path, monkeypatch):
    """Point the engine's data directory (signal log, long stats, universe cache) at a temp folder."""
    import engine as E
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setattr(E, "DATA_DIR", str(d))
    monkeypatch.setattr(E, "SIGNALS_CSV", str(d / "signals_log.csv"))
    monkeypatch.setattr(E, "LONG_STATS_CSV", str(d / "long_stats.csv"))
    monkeypatch.setattr(E, "UNIVERSE_CSV", str(d / "universe.csv"))
    monkeypatch.setattr(E, "EXCLUSIONS_CSV", str(d / "exclusions.csv"))
    return str(d)


@pytest.fixture(autouse=True)
def _no_yahoo(monkeypatch):
    """Tests never go to Yahoo or NSE's index files: both answer "nothing" at once."""
    try:
        import yfinance as yf
        monkeypatch.setattr(yf, "download", lambda *a, **k: pd.DataFrame())
    except ImportError:
        pass
    import market as M
    monkeypatch.setattr(M, "nse_nifty_close", lambda day: float("nan"))

    def _no_quotes(*a, **k):
        raise RuntimeError("no network in tests")
    monkeypatch.setattr(M, "live_quotes", _no_quotes)
    try:
        import streamlit as st
        st.cache_data.clear()                  # one test's (empty) price answer must not reach the next
    except Exception:
        pass
