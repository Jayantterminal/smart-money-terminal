"""Runs app.py in the REAL Streamlit (streamlit.testing AppTest, no browser) so that wrong widget arguments, version
mismatches and exceptions in the page code show up. Skipped automatically when Streamlit is not installed."""
import io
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


FIXTURE = os.path.join(os.path.dirname(__file__), "data", "fpi_2026-10-31.xlsx")


@pytest.mark.skipif(not os.path.exists(FIXTURE), reason="sample NSDL file not present")
def test_nsdl_upload_then_save_works_in_real_streamlit(snap_env, monkeypatch):
    """The 'Save to history' click used to crash (session_state written after the widget existed)."""
    import streamlit as st
    pytest.importorskip("openpyxl")
    data = open(FIXTURE, "rb").read()

    def fake_uploader(*a, **k):
        b = io.BytesIO(data)
        b.name = "oct31.xlsx"
        return b
    monkeypatch.setattr(st, "file_uploader", fake_uploader)
    at = _run(monkeypatch, nav="Sectors")
    assert not at.exception, [e.value for e in at.exception]
    assert "Recognised the NSDL" in _texts(at)
    at.button(key="fn_save").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert FN.fortnights(FN.load_history(snap_env)) == ["2026-10-15", "2026-10-31"]
    assert "from your uploaded file" in _texts(at)                 # the page switched to the Excel view by itself


def test_pending_source_switch_is_applied_before_the_widget(snap_env, monkeypatch):
    FN.save_history(snap_env, pd.DataFrame([{"Fortnight": "2026-10-31", "Sector": "Sector A", "Value": 5.0, "Kind": "flow"}]))
    at = _run(monkeypatch, nav="Sectors")
    at.session_state["rot_src"] = "Delivery data"
    at.run()
    assert "from your uploaded file" not in _texts(at)
    at.session_state["_rot_src_next"] = "Fortnightly Excel"
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "from your uploaded file" in _texts(at)


@pytest.mark.skipif(not os.path.exists(FIXTURE), reason="sample NSDL file not present")
def test_multi_file_upload_saves_all_fortnights(snap_env, monkeypatch):
    import streamlit as st
    pytest.importorskip("openpyxl")
    files = []
    for n in ("fpi_2026-09-15.xlsx", "fpi_2026-10-31.xlsx"):
        b = io.BytesIO(open(os.path.join(os.path.dirname(__file__), "data", n), "rb").read())
        b.name = n
        files.append(b)
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: list(files))
    at = _run(monkeypatch, nav="Sectors")
    assert not at.exception, [e.value for e in at.exception]
    assert "2 of 2 files read" in _texts(at)
    at.button(key="fn_save").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(FN.fortnights(FN.load_history(snap_env))) >= 4


def test_pullback_screen_card_exists(snap_env, monkeypatch):
    at = _run(monkeypatch)
    assert not at.exception, [e.value for e in at.exception]
    assert "Pullback Setups" in _texts(at)


def test_big_money_screens_and_stock_footprint(snap_env, monkeypatch):
    at = _run(monkeypatch, cat="Big money")
    assert not at.exception, [e.value for e in at.exception]
    assert "Institutional Footprint" in _texts(at)
    for scr_key in ("footprint", "dealbuy", "quiet"):
        a2 = _run(monkeypatch, screen=scr_key)
        assert not a2.exception, (scr_key, [e.value for e in a2.exception])
    a3 = _run(monkeypatch, _pending="ACC00")
    assert not a3.exception, [e.value for e in a3.exception]
    assert "Big-money footprint" in _texts(a3)


def test_continuous_buying_and_sector_drilldown(snap_env, monkeypatch):
    f = os.path.join(snap_env, "snapshot", "screener.csv.gz")
    snap = pd.read_csv(f)
    snap.loc[snap.index[:8], "Sector"] = "Metals and Mining"                 # a sector the NSDL name can match
    snap.to_csv(f, index=False, compression="gzip")
    rows = [{"Fortnight": d, "Sector": "Metals & Mining", "Value": 100.0, "Kind": "flow"}
            for d in ("2026-09-30", "2026-10-15", "2026-10-31", "2026-11-15", "2026-11-30", "2026-12-15")]
    FN.save_history(snap_env, pd.DataFrame(rows))
    at = _run(monkeypatch, nav="Sectors")
    assert not at.exception, [e.value for e in at.exception]
    txt = _texts(at)
    assert "Continuous FPI buying" in txt and "3+ months of continuous FPI buying" in txt
    assert "where the money went" not in txt                       # nothing opens until a row is tapped
    at.session_state["cb_tbl"] = {"selection": {"rows": [], "columns": [], "cells": [(0, 0)]}}     # tap the first row
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "where the money went" in _texts(at)
    assert "FPI money (NSDL" in _texts(at) and "Month by month" in _texts(at) and "Fortnight by fortnight" in _texts(at)


def test_stock_page_shows_only_search_until_a_stock_is_chosen(snap_env, monkeypatch):
    at = _run(monkeypatch, nav="Stock")
    assert not at.exception, [e.value for e in at.exception]
    assert "Why it is flagged" not in _texts(at) and "Big-money footprint" not in _texts(at)
    at2 = _run(monkeypatch, nav="Stock", stock_pick="ACC00")
    assert not at2.exception, [e.value for e in at2.exception]
    assert "Big-money footprint" in _texts(at2)


def test_tick_filter_hides_unticked_values(snap_env, monkeypatch):
    for fn in ("screener.csv.gz", "bh10.csv.gz"):
        f = os.path.join(snap_env, "snapshot", fn)
        d = pd.read_csv(f)
        d["Sector"] = ["Alpha" if i % 2 else "Beta" for i in range(len(d))]
        d.to_csv(f, index=False, compression="gzip")
    at = _run(monkeypatch, screen="climbers")
    assert not at.exception, [e.value for e in at.exception]
    boxes = [c for c in at.checkbox if str(c.key).startswith("flt_") and str(c.key).endswith("_Sector_Alpha")]
    assert boxes, [str(c.key) for c in at.checkbox][:10]
    n_all = len(at.dataframe[0].value)
    boxes[0].uncheck().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.dataframe[0].value) < n_all                      # the unticked sector's rows are gone


def test_indices_view_compares_and_cross_checks(snap_env, monkeypatch):
    import market as M
    import numpy as np
    idx = pd.bdate_range(end="2026-12-18", periods=120)
    closes = pd.DataFrame({"^NSEI": np.linspace(100, 110, 120), "^BSESN": np.linspace(100, 108, 120),
                           "^CNXIT": np.linspace(100, 130, 120), "^NSEBANK": np.linspace(100, 90, 120)}, index=idx)
    monkeypatch.setattr(M, "fetch_index_closes", lambda *a, **k: closes)
    at = _run(monkeypatch, nav="Market", mkt="Indices")
    assert not at.exception, [e.value for e in at.exception]
    df = at.dataframe[0].value
    assert {"Sensex", "Bank Nifty", "Nifty IT", "Nifty 50"} <= set(df["Index"])
    assert "Verdict" in df.columns and "Delivery_Flow_1M" in df.columns
    monkeypatch.setattr(M, "fetch_index_closes", lambda *a, **k: pd.DataFrame())
    at2 = _run(monkeypatch, nav="Market", mkt="Indices")
    assert not at2.exception, [e.value for e in at2.exception]


def test_undo_only_for_a_week_after_saving(snap_env, monkeypatch):
    today = pd.Timestamp.now(tz="Asia/Kolkata").strftime("%Y-%m-%d")
    rows = [{"Fortnight": "2026-11-30", "Sector": "Sector A", "Value": 5.0, "Kind": "flow", "Source": "", "SavedAt": "2026-01-01"},
            {"Fortnight": "2026-12-15", "Sector": "Sector A", "Value": 7.0, "Kind": "flow", "Source": "", "SavedAt": today}]
    FN.save_history(snap_env, pd.DataFrame(rows))
    at = _run(monkeypatch, nav="Sectors")
    assert not at.exception, [e.value for e in at.exception]
    ms = [m for m in at.multiselect if m.key == "fn_drop"]
    assert ms and ms[0].options == ["2026-12-15"]                  # the old fortnight cannot be removed
    ms[0].select("2026-12-15")
    at.run()
    at.button(key="fn_remove").click().run()
    assert FN.fortnights(FN.load_history(snap_env)) == ["2026-11-30"]
