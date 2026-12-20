"""Runs app.py in the REAL Streamlit (streamlit.testing AppTest, no browser) so that wrong widget arguments, version
mismatches and exceptions in the page code show up. Skipped automatically when Streamlit is not installed."""
import os

import pandas as pd
import pytest

pytest.importorskip("streamlit.testing.v1")
from streamlit.testing.v1 import AppTest  # noqa: E402

import fortnightly as FN  # noqa: E402
from test_app_smoke import APP, FAKE_EXT, snap_env  # noqa: E402,F401
from test_daily_job import job_env  # noqa: E402,F401


def _run(monkeypatch, **state):
    import extdata as X
    monkeypatch.setattr(X, "fetch_all", lambda sym: FAKE_EXT)
    monkeypatch.setattr(X, "fetch_market_caps", lambda *a, **k: {})
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    return at


def _texts(at):
    return " ".join(str(m.value) for m in at.markdown)


@pytest.mark.parametrize("nav", ["Screens", "Sectors", "Stock", "Market"])
def test_pages_render_without_exception(snap_env, monkeypatch, nav):
    at = _run(monkeypatch, nav=nav)
    assert not at.exception, [e.value for e in at.exception]


def test_momentum_screen_has_1m_and_market_cap(snap_env, monkeypatch):
    at = _run(monkeypatch, screen="climbers")
    assert not at.exception, [e.value for e in at.exception]
    df = at.dataframe[0].value                                     # the table the user sees
    cols = list(df.columns)
    assert "Ret_1M" in cols and "MCap_Cr" in cols
    assert cols.index("Ret_1M") == cols.index("Ret_10D") + 1       # 1M sits right after 10D


def test_stock_dialog_uses_callouts_and_direct_tickertape(snap_env, monkeypatch):
    at = _run(monkeypatch, _pending="ACC00")
    assert not at.exception, [e.value for e in at.exception]
    assert not at.warning and not at.info                          # no Streamlit alert widgets (they went black)


def test_sectors_page_driven_by_uploaded_fortnightly_data(snap_env, monkeypatch):
    rows = []
    for d, vals in (("2026-12-01", (100, -200)), ("2026-12-15", (400, -100))):
        for sec, v in zip(("Sector A", "Sector B"), vals):
            rows.append({"Fortnight": d, "Sector": sec, "Value": v, "Kind": "flow"})
    FN.save_history(snap_env, pd.DataFrame(rows))
    at = _run(monkeypatch, nav="Sectors")
    assert not at.exception, [e.value for e in at.exception]
    txt = _texts(at)
    assert "from your uploaded file" in txt                       # the Excel-driven view, not the delivery one
    assert "2026-12-15" in txt


def test_leading_sectors_screen_names_its_source(snap_env, monkeypatch):
    FN.save_history(snap_env, pd.DataFrame([{"Fortnight": "2026-12-15", "Sector": "Sector A", "Value": 5.0, "Kind": "flow"}]))
    at = _run(monkeypatch)                                         # Screens home lists the cards
    assert not at.exception, [e.value for e in at.exception]
    assert "source: fortnightly Excel" in _texts(at) or "source: delivery data" in _texts(at)
