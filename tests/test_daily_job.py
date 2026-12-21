"""End-to-end run of daily_job.main() on synthetic data with every network call replaced."""
import json
import os
import sys

import pandas as pd
import pytest

import alt_data as A
import daily_job as J
import engine as E
import extdata as X
import market as M
import snapshot as S
from conftest import make_hist


@pytest.fixture()
def job_env(tmp_data, monkeypatch):
    hist = make_hist(n_days=80)
    info = {"days": 80, "errors": 0, "missing": 0, "delivery_cov": 100.0, "dropped": 0, "invalid": 0}
    monkeypatch.setattr(J, "DATA", tmp_data)
    monkeypatch.setattr(J, "fetch_with_wait", lambda *_: (hist.copy(), dict(info)))
    monkeypatch.setattr(E, "fetch_sector_map", lambda: {})
    monkeypatch.setattr(E, "fetch_company_map", lambda: {"ACC00": "Acme Metals Ltd"})
    nifty = pd.DataFrame({"Date": pd.bdate_range(end="2026-12-18", periods=300), "Close": 24000.0})
    nifty["Close"] = nifty["Close"] + range(300)
    monkeypatch.setattr(M, "fetch_index", lambda *a, **k: nifty.copy())
    monkeypatch.setattr(A, "fetch_bulk_block_deals", lambda: pd.DataFrame())
    monkeypatch.setattr(X, "fetch_market_caps", lambda *a, **k: {"ACC00": 12345.67, "STK10": 800.0})
    monkeypatch.setattr(X, "refresh_sector_extra", lambda *a, **k: 0)
    monkeypatch.setattr(A, "fetch_fiidii", lambda: {"fii_net": -120.5, "dii_net": 340.0})
    monkeypatch.setattr(A, "fetch_insider_trades", lambda days_back=7: pd.DataFrame())
    monkeypatch.setattr(sys, "argv", ["daily_job.py", "--no-telegram", "--max-wait-min", "0"])
    for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    return tmp_data


def test_job_writes_log_status_and_a_loadable_snapshot(job_env):
    assert J.main() == 0
    status = json.load(open(os.path.join(job_env, "last_run.json")))
    assert status["asof"] == "2026-12-18"
    assert status["snapshot"] == "written"
    assert status["accumulation"] > 0 and status["logged"] == status["accumulation"]
    assert status["telegram"].startswith("no creds")
    snap = S.load_snapshot(job_env)
    assert snap is not None
    scr = snap["scr"]
    assert scr.loc[scr.Symbol == "ACC00", "Company"].iloc[0] == "Acme Metals Ltd"
    assert {"Signal_Age", "New_Signal", "Tier_Note", "Valid_Until", "Reentry"}.issubset(scr.columns)
    assert snap["meta"]["fiidii"]["dii_net"] == 340.0
    assert snap["meta"]["nifty_snap"]["price"] > 0
    assert len(snap["nifty"]) == 300 and not snap["bh10"].empty
    bh = snap["bh10"]
    assert {"Ret_1M", "MCap_Cr"}.issubset(bh.columns)          # 1M return + market cap reach the snapshot
    assert abs(bh.loc[bh.Symbol == "ACC00", "MCap_Cr"].iloc[0] - 12345.67) < 0.01
    assert bh.Ret_1M.notna().all()                              # 80 synthetic sessions >= 22 closes
    # every symbol in the signal log has history, so the Track record page can replay it
    log = E.load_signal_log()
    assert set(log.symbol) <= set(snap["hist"].Symbol)


def test_second_run_same_day_is_idempotent(job_env):
    assert J.main() == 0
    n1 = len(E.load_signal_log())
    assert J.main() == 0
    assert len(E.load_signal_log()) == n1                    # same-day rows are replaced, not duplicated
    assert S.load_snapshot(job_env) is not None


def test_snapshot_failure_does_not_kill_the_job(job_env, monkeypatch):
    monkeypatch.setattr(S, "save_snapshot", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert J.main() == 0
    status = json.load(open(os.path.join(job_env, "last_run.json")))
    assert status["snapshot"].startswith("failed")
