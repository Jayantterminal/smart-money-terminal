import io

import numpy as np
import pandas as pd
import pytest

import fortnightly as F

openpyxl = pytest.importorskip("openpyxl")


def _xlsx(rows, sheet="Sheet1"):
    """Bytes of an .xlsx whose first sheet holds `rows` exactly as given (no header handling)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    bio.name = "fpi_sectors.xlsx"
    return bio


def _single_fortnight_file(date_text="Fortnight ended 15-Dec-2026", net=(1200.5, -300.0, 80.0, -50.0)):
    rows = [["Sector-wise FPI investment"], [date_text], [],
            ["Sr. No.", "Sector", "Gross Purchases (Rs Cr)", "Net Investment (Rs Cr)", "AUC (Rs Cr)"],
            [1, "Financial Services", 9000, net[0], 500000],
            [2, "Information Technology", 7000, net[1], 300000],
            [3, "Fast Moving Consumer Goods", 1500, net[2], 90000],
            [4, "Oil Gas & Consumable Fuels", 1100, net[3], 120000],
            ["", "Total", 18600, sum(net), 1010000]]
    return _xlsx(rows)


def test_reads_header_sector_value_date_and_drops_total():
    raw = F.read_raw_sheets(_single_fortnight_file())
    tbl, above = F.table_from_raw(raw["Sheet1"])
    assert list(tbl.columns)[:2] == ["Sr. No.", "Sector"]
    assert len(tbl) == 4                                            # Total row removed
    g = F.guess_columns(tbl)
    assert g["sector"] == "Sector"
    assert g["value"] == "Net Investment (Rs Cr)"                   # not Gross Purchases, not the serial number
    assert g["kind"] == "flow" and not g["wide"]
    assert F.guess_fortnight(above, "Sheet1", "x.xlsx") == pd.Timestamp("2026-12-15")
    long = F.build_long(tbl, g["sector"], g["value"], F.guess_fortnight(above), kind="flow")
    assert len(long) == 4 and set(long.Fortnight) == {"2026-12-15"}
    assert long.set_index("Sector").Value["Information Technology"] == -300.0


def test_value_like_auc_is_detected_as_holding():
    tbl = pd.DataFrame({"Sector": ["A", "B"], "AUC (Rs Cr)": [10.0, 20.0], "Gross": [1, 2]})
    assert F.guess_columns(tbl)["kind"] == "holding"


def test_numbers_as_text_brackets_and_commas():
    assert F._num("1,234.5") == 1234.5 and F._num("(250)") == -250 and np.isnan(F._num("-")) and F._num(7) == 7.0


def test_wide_layout_one_column_per_fortnight():
    rows = [["Sector", "01-Dec-2026", "15-Dec-2026"],
            ["Financial Services", 100, 300], ["Healthcare", 50, -20], ["Total", 150, 280]]
    raw = F.read_raw_sheets(_xlsx(rows))
    tbl, _ = F.table_from_raw(raw["Sheet1"])
    g = F.guess_columns(tbl)
    assert len(g["wide"]) == 2
    long = F.build_long(tbl, g["sector"], wide=g["wide"])
    assert sorted(long.Fortnight.unique()) == ["2026-12-01", "2026-12-15"] and len(long) == 4


def test_history_merge_replaces_same_fortnight_and_roundtrips(tmp_path):
    a = pd.DataFrame({"Fortnight": ["2026-12-01"] * 2, "Sector": ["A", "B"], "Value": [10.0, -5.0], "Kind": "flow"})
    a2 = pd.DataFrame({"Fortnight": ["2026-12-01"], "Sector": ["A"], "Value": [99.0], "Kind": "flow"})
    m = F.merge_history(a, a2)
    assert len(m) == 2 and m.set_index("Sector").Value["A"] == 99.0
    F.save_history(str(tmp_path), m)
    back = F.load_history(str(tmp_path))
    assert back.equals(m)
    assert F.load_history(str(tmp_path / "missing")).empty
    assert F.fortnights(F.drop_fortnights(m, ["2026-12-01"])) == []


def _hist(prev, last, kind="flow"):
    rows = []
    for d, vals in (("2026-12-01", prev), ("2026-12-15", last)):
        for s, v in vals.items():
            rows.append({"Fortnight": d, "Sector": s, "Value": v, "Kind": kind})
    return pd.DataFrame(rows)


def test_quadrants_from_two_fortnights():
    h = _hist({"Fin": 100, "IT": -200, "Pharma": 300, "Metals": -50},
              {"Fin": 400, "IT": -100, "Pharma": 100, "Metals": -150})
    r = F.rotation(h).set_index("Sector")
    assert r.Quadrant.to_dict() == {"Fin": "Leading", "IT": "Improving", "Pharma": "Weakening", "Metals": "Lagging"}
    assert r.Change["Fin"] == 300 and r.Latest["IT"] == -100
    assert r.Latest_Date.iloc[0] == "2026-12-15"


def test_single_fortnight_uses_sign_only():
    h = _hist({}, {"Fin": 5, "IT": -5})
    r = F.rotation(h).set_index("Sector")
    assert r.Quadrant["Fin"] == "Leading" and r.Quadrant["IT"] == "Lagging" and r.Change.isna().all()


def test_holding_kind_turns_into_change_between_fortnights():
    h = _hist({"Fin": 1000, "IT": 500}, {"Fin": 1100, "IT": 450}, kind="holding")
    r = F.rotation(h).set_index("Sector")                 # only one flow exists (second minus first)
    assert r.Latest["Fin"] == 100 and r.Latest["IT"] == -50
    assert r.Quadrant["Fin"] == "Leading" and r.Quadrant["IT"] == "Lagging"


def test_sector_name_matching():
    app = ["Financial Services", "Information Technology", "Fast Moving Consumer Goods",
           "Oil Gas & Consumable Fuels", "Automobile and Auto Components", "Healthcare"]
    mp = F.match_sectors(["FINANCIAL SERVICES", "IT", "FMCG", "Oil, Gas & Consumable Fuels", "Auto", "Pharma",
                          "Something Odd"], app)
    assert mp["FINANCIAL SERVICES"] == "Financial Services" and mp["IT"] == "Information Technology"
    assert mp["FMCG"] == "Fast Moving Consumer Goods" and mp["Oil, Gas & Consumable Fuels"] == "Oil Gas & Consumable Fuels"
    assert mp["Auto"] == "Automobile and Auto Components" and mp["Pharma"] == "Healthcare"
    assert mp["Something Odd"] is None


def test_good_app_sectors_lists_unmatched():
    h = _hist({"Financial Services": 1, "Weird Name": 1}, {"Financial Services": 5, "Weird Name": 9})
    good, unmatched = F.good_app_sectors(F.rotation(h), ["Financial Services", "Healthcare"])
    assert good == {"Financial Services"} and unmatched == ["Weird Name"]


def test_history_csv_is_recognised_for_restore():
    tbl = pd.DataFrame({"Fortnight": ["2026-12-01"], "Sector": ["A"], "Value": [1.0], "Kind": ["flow"]})
    assert F.is_history_csv(tbl) and not F.is_history_csv(pd.DataFrame({"Sector": ["A"]}))


def test_merge_history_preserves_other_kinds_for_same_sector_and_period():
    old = pd.DataFrame({"Fortnight": ["2026-12-15"], "Sector": ["A"],
                        "Value": [100.0], "Kind": ["flow"]})
    new = pd.DataFrame({"Fortnight": ["2026-12-15"], "Sector": ["A"],
                        "Value": [500.0], "Kind": ["holding"]})
    merged = F.merge_history(old, new)
    assert len(merged) == 2
    assert set(merged.Kind) == {"flow", "holding"}


def test_three_fortnight_buying_requires_three_consecutive_positive_periods():
    h = pd.DataFrame([
        {"Fortnight": d, "Sector": sec, "Value": val, "Kind": "flow"}
        for d, sec, val in [
            ("2026-07-15", "A", 100), ("2026-07-31", "A", 150),
            ("2026-08-15", "A", 200), ("2026-07-15", "B", 300),
            ("2026-07-31", "B", -10), ("2026-08-15", "B", 400),
        ]
    ])
    r = F.three_fortnight_buying(h, min_total_cr=100, heavy_quantile=0.75)
    assert r.Sector.tolist() == ["A"]
    assert r.iloc[0].Total_3_Cr == 450


def test_three_fortnight_buying_does_not_bridge_missing_period():
    h = pd.DataFrame([
        {"Fortnight": d, "Sector": "A", "Value": 100, "Kind": "flow"}
        for d in ["2026-07-15", "2026-07-31", "2026-09-30", "2026-10-15"]
    ])
    assert F.three_fortnight_buying(h).empty


def test_nsdl_fpi_parser_extracts_equity_inr_crore_and_reconciles():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.cell(1, 27).value = "Net Investment July 01-15, 2026"
    ws.cell(1, 51).value = "Net Investment July 16-31, 2026"
    ws.cell(4, 2).value = "Sectors"
    ws.cell(5, 2).value = "Automobile and Auto Components"
    ws.cell(5, 27).value = 120.0
    ws.cell(5, 51).value = 150.0
    ws.cell(6, 2).value = "Capital Goods"
    ws.cell(6, 27).value = -20.0
    ws.cell(6, 51).value = 30.0
    ws.cell(7, 2).value = "Grand Total"
    ws.cell(7, 27).value = 100.0
    ws.cell(7, 51).value = 180.0
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    bio.name = "nsdl_fpi.xlsx"
    out = F.parse_nsdl_fpi_sector_file(bio)
    assert sorted(out.Fortnight.unique()) == ["2026-07-15", "2026-07-31"]
    assert out.set_index(["Fortnight", "Sector"]).Value["2026-07-15", "Automobile and Auto Components"] == 120
    assert out.attrs["total_reconciliation"][0]["Difference_Cr"] == 0
