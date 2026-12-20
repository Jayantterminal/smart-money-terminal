"""Runs app.py end to end against a real snapshot built by daily_job.main(), with a fake Streamlit."""
import os
import runpy
import sys

import pytest

import st_stub
from test_daily_job import job_env  # noqa: F401  (fixture)
import daily_job as J

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


def run_app(monkeypatch, force=None, state=None):
    st = st_stub.install(monkeypatch, force=force, state=state)
    try:
        runpy.run_path(APP, run_name="__main__")
    except st_stub.Stop:
        pass
    return st


@pytest.fixture()
def snap_env(job_env):  # noqa: F811
    assert J.main() == 0
    return job_env


@pytest.mark.parametrize("nav", ["Screens", "Sectors", "Stock", "Market"])
def test_every_page_runs(snap_env, monkeypatch, nav):
    st = run_app(monkeypatch, force={"nav": nav})
    assert not st.calls["errors"], st.calls["errors"]
    assert st.calls["dataframe"] >= 0


@pytest.mark.parametrize("view", ["Breadth", "Deals", "Track record"])
def test_market_views(snap_env, monkeypatch, view):
    st = run_app(monkeypatch, force={"nav": "Market", "mkt": view})
    assert not st.calls["errors"], st.calls["errors"]


@pytest.mark.parametrize("screen", ["actionable", "strong", "fresh", "sectors", "reentry", "bulk", "allacc",
                                    "volsurge", "deliv", "climbers", "activity", "extended", "dist"])
def test_every_screen_opens(snap_env, monkeypatch, screen):
    st = run_app(monkeypatch, state={"screen": screen})
    assert not st.calls["errors"], st.calls["errors"]


def test_stock_dialog_opens(snap_env, monkeypatch):
    st = run_app(monkeypatch, state={"_pending": "ACC00"})
    assert not st.calls["errors"], st.calls["errors"]


def test_missing_snapshot_falls_back_to_live_loader(job_env, monkeypatch):
    # no daily job run -> no snapshot -> the app must use the live path (stubbed to a small synthetic history)
    import engine as E
    from conftest import make_hist
    monkeypatch.setattr(E, "fetch_history", lambda days=65: (make_hist(n_days=70), {"days": 65, "errors": 0, "delivery_cov": 99.0}))
    st = run_app(monkeypatch, force={"nav": "Screens"})
    assert not st.calls["errors"], st.calls["errors"]
