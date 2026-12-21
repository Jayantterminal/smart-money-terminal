import numpy as np
import pandas as pd
import pytest

import ui_utils as U


def test_table_height_fits_rows_but_is_capped():
    assert U.table_height(7) < 400                 # 7 stocks no longer get a 520 px block
    assert U.table_height(1000) == 640
    assert U.table_height(0) == U.table_height(1) < U.table_height(3)     # no empty rows under a one-row table


def test_links_handle_special_symbols():
    assert U.tradingview_url("M&M").endswith("NSE:M%26M")
    assert U.tradingview_url("TCS").endswith("symbol=NSE:TCS")
    assert U.screener_url("BAJAJ-AUTO").endswith("/company/BAJAJ-AUTO/")


def test_age_label():
    assert [U.age_label(x) for x in (0, 1, 3, None, "x")] == ["-", "New", "3d", "-", "-"]


def _frame():
    return pd.DataFrame({
        "Symbol": ["AAA", "BBB", "CCC"], "Company": ["Aaa Ltd", None, "Ccc Ltd"],
        "Price": [59100.0, 245.3, 10.0], "Chg_Pct": [1.2, -0.8, 0.0],
        "Signal": ["Strong Accumulation", "Accumulation", "Neutral"],
        "Entry_Status": ["In zone", "Above zone (wait)", "Below zone"],
        "Signal_Age": [1, 3, 0], "Fresh": ["None", "Spike today", ""],
        "Reentry": ["🆕 First time", "🔁 Second chance", None],
        "Plan_Valid": [True, True, False], "SL": [58000.0, 230.0, 9.0], "T1": [61000.0, 260.0, 12.0],
        "Risk_Pct": [1.9, 6.2, 10.0], "RR_Net": [1.6, 1.4, 0.5],
    })


def test_prepare_view_labels_and_hides_invalid_plan_numbers():
    v = U.prepare_view(_frame())
    assert v.Age.tolist() == ["New", "3d", "-"]
    assert v.Fresh.tolist() == ["-", "Spike today", "-"]
    assert v.Reentry.tolist() == ["-", "🔁 Second chance", "-"]
    assert v.Entry_Status.tolist() == ["In zone", "Above zone", "Below zone"]
    assert v.loc[2, ["SL", "T1", "Risk_Pct", "RR_Net"]].isna().all()
    assert v.loc[0, "SL"] == 58000.0


def test_company_falls_back_to_symbol_when_column_missing():
    f = _frame().drop(columns="Company")
    assert U.prepare_view(f).Company.tolist() == ["AAA", "BBB", "CCC"]


def test_style_table_formats_commas_and_forces_light_cells():
    v = U.prepare_view(_frame())[["Symbol", "Price", "Chg_Pct", "Signal", "Entry_Status"]]
    sty = U.style_table(v, {"Price": "₹{:,.2f}", "Chg_Pct": "{:+.2f}%"}, ["Chg_Pct"])
    html = sty.to_html()
    assert "₹59,100.00" in html and "₹245.30" in html          # same comma style everywhere
    assert "+1.20%" in html and "-0.80%" in html
    assert "background-color:#ffffff" in html.replace(" ", "")  # explicit light background on plain cells
    assert "color:#15803d" in html.replace(" ", "")             # green for the positive change
    assert "color:#dc2626" in html.replace(" ", "")             # red for the negative change
    # underlying data stays numeric (sorting works)
    assert sty.data["Price"].dtype.kind == "f"


def test_position_size_basic_and_cap():
    r = U.position_size(500000, 1.0, 100.0, 95.0, 100)          # risk 5000 / 5 per share = 1000 sh
    assert r["ok"] and r["qty"] == 1000 and r["risk_amt"] == 5000 and not r["capped"]
    r = U.position_size(500000, 1.0, 100.0, 95.0, 10)           # 10% cap = 500 sh
    assert r["qty"] == 500 and r["capped"] and r["risk_pct_actual"] == pytest.approx(0.5)


def test_position_size_errors():
    assert not U.position_size(0, 1, 100, 95)["ok"]
    assert not U.position_size(500000, 1, 100, 105)["ok"]       # stop above entry
    assert not U.position_size("x", 1, 100, 95)["ok"]
    tiny = U.position_size(1000, 0.5, 5000, 4500)
    assert tiny["ok"] and tiny["qty"] == 0 and tiny["error"]


def test_password_hash_roundtrip_and_plain():
    h = U.make_password_hash("s3cret!", iterations=1000)
    assert h.startswith("pbkdf2_sha256$1000$")
    assert U.verify_password("s3cret!", hashed=h)
    assert not U.verify_password("s3cret", hashed=h)
    assert not U.verify_password("s3cret!", hashed="garbage")
    assert U.verify_password("abc", plain="abc") and not U.verify_password("abd", plain="abc")
    assert not U.verify_password("", plain="") and not U.verify_password("x")
    # a stored hash wins over a plain password
    assert not U.verify_password("plain", plain="plain", hashed=h)


def test_login_guard_locks_and_backs_off():
    g = U.LoginGuard(max_fails=3, base_lock=10, max_lock=40)
    assert g.fail(0) == 0 and g.fail(0) == 0
    assert g.fail(0) == 10 and g.seconds_locked(5) == 5
    assert g.seconds_locked(11) == 0
    assert g.fail(11) == 20 and g.fail(40) == 40 and g.fail(100) == 40   # doubles, then capped
    g.ok()
    assert g.seconds_locked(0) == 0 and g.fails == 0


def test_clicked_row_reads_cell_or_row_from_dict_or_object():
    import types
    assert U.clicked_row({"selection": {"rows": [], "columns": [], "cells": [(3, "Price")]}}) == 3
    assert U.clicked_row({"selection": {"rows": [2], "columns": [], "cells": []}}) == 2
    assert U.clicked_row({"selection": {"rows": [], "cells": []}}) is None
    assert U.clicked_row(None) is None
    obj = types.SimpleNamespace(selection=types.SimpleNamespace(rows=[], cells=[[5, "Symbol"]]))
    assert U.clicked_row(obj) == 5


def test_version_and_disclaimer_present():
    import version
    assert version.__version__ and "not investment advice" in version.DISCLAIMER.lower()
