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


def test_sector_name_matching_app_to_upload():
    ups = ["Automobile and Auto Components", "Fast Moving Consumer Goods", "Financial Services", "Healthcare",
           "Information Technology", "Metals & Mining", "Oil, Gas & Consumable Fuels", "Construction Materials"]
    app = ["FMCG", "Automobile", "Financial Services", "Pharmaceuticals", "Information Technology", "Metals", "Mining",
           "Oil Gas & Consumable Fuels", "Cement", "Strange Sector"]
    mp = F.match_sectors(app, ups)
    assert mp["FMCG"] == "Fast Moving Consumer Goods" and mp["Automobile"] == "Automobile and Auto Components"
    assert mp["Pharmaceuticals"] == "Healthcare" and mp["Cement"] == "Construction Materials"
    assert mp["Oil Gas & Consumable Fuels"] == "Oil, Gas & Consumable Fuels"
    assert mp["Metals"] == "Metals & Mining" and mp["Mining"] == "Metals & Mining"     # two app sectors, one uploaded group
    assert mp["Strange Sector"] is None
    g = F.app_sectors_by_upload(app, ups)
    assert sorted(g["Metals & Mining"]) == ["Metals", "Mining"]


def test_good_app_sectors_covers_every_app_sector_of_a_group():
    h = _hist({"Metals & Mining": 1, "Healthcare": 5, "Weird Name": 1},
              {"Metals & Mining": 9, "Healthcare": 1, "Weird Name": 9})
    rot = F.rotation(h)
    good, unmatched = F.good_app_sectors(rot, ["Metals", "Mining", "Healthcare", "Power"])
    assert good == {"Metals", "Mining"}                      # Healthcare is Weakening, Power has no upload row
    assert unmatched == ["Weird Name"]


def test_flow_and_auc_rows_of_one_date_do_not_overwrite_each_other():
    a = pd.DataFrame([{"Fortnight": "2026-10-15", "Sector": "A", "Value": 5.0, "Kind": "flow"},
                      {"Fortnight": "2026-10-15", "Sector": "A", "Value": 1000.0, "Kind": "auc"}])
    m = F.merge_history(a, a)
    assert len(m) == 2 and set(m.Kind) == {"flow", "auc"}
    assert F.fortnights(m) == ["2026-10-15"]


def test_rotation_scales_by_auc_so_size_alone_does_not_win():
    rows = []
    for d, big, small in (("2026-09-30", 100, 10), ("2026-10-15", 300, 40)):
        rows += [{"Fortnight": d, "Sector": "Big", "Value": big, "Kind": "flow"},
                 {"Fortnight": d, "Sector": "Small", "Value": small, "Kind": "flow"}]
    for d, big, small in (("2026-09-15", 1_000_000, 1_000), ("2026-09-30", 1_000_000, 1_000)):   # start-of-period AUC
        rows += [{"Fortnight": d, "Sector": "Big", "Value": big, "Kind": "auc"},
                 {"Fortnight": d, "Sector": "Small", "Value": small, "Kind": "auc"}]
    r = F.rotation(pd.DataFrame(rows)).set_index("Sector")
    assert r.Basis.iloc[0] == "pct"
    assert abs(r.Latest_Pct["Big"] - 0.03) < 1e-9 and abs(r.Latest_Pct["Small"] - 4.0) < 1e-9
    assert r.index[0] == "Small"                              # sorted by change in % terms: the small sector leads


def test_history_csv_is_recognised_for_restore():
    tbl = pd.DataFrame({"Fortnight": ["2026-12-01"], "Sector": ["A"], "Value": [1.0], "Kind": ["flow"]})
    assert F.is_history_csv(tbl) and not F.is_history_csv(pd.DataFrame({"Sector": ["A"]}))


# ------------------------------------------------------------------ the real NSDL files
import glob  # noqa: E402
import os  # noqa: E402

DATA = os.path.join(os.path.dirname(__file__), "data")
REAL = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "data", "fpi_*.xlsx")))


def _parse_real(path):
    return F.parse_nsdl(list(F.read_raw_sheets(path).values())[0])


@pytest.mark.skipif(not REAL, reason="sample NSDL files not present")
def test_real_nsdl_files_are_recognised_and_add_up_to_the_grand_total():
    for path in REAL:
        raw = list(F.read_raw_sheets(path).values())[0]
        p = _parse_real(path)
        assert p is not None and len(p["blocks"]) == 4 and len(p["rows"]) == 24
        assert [b["kind"] for b in p["blocks"]] == ["auc", "net", "net", "auc"]
        assert "Equity" in p["cats"] and "Total" in p["cats"] and "Mutual Funds - Equity" in p["cats"]
        gt = [i for i in range(len(raw)) if str(raw.iat[i, 1]).strip() == "Grand Total"][0]
        every = F.nsdl_long(p, "Equity", skip_non_sectors=False)
        for b in p["blocks"]:
            want = F._num(raw.iat[gt, b["col"] + p["cats"]["Equity"]])
            got = every[(every.Fortnight == b["date"].strftime("%Y-%m-%d")) &
                        (every.Kind == ("flow" if b["kind"] == "net" else "auc"))].Value.sum()
            assert abs(got - want) <= 5, (path, b["title"], got, want)        # sector rounding only


@pytest.mark.skipif(not REAL, reason="sample NSDL files not present")
def test_real_files_merge_into_seven_consistent_fortnights():
    hist = pd.DataFrame(columns=F.HISTORY_COLS)
    seen = {}
    for path in REAL:
        long = F.nsdl_long(_parse_real(path), "Equity")
        assert not set(long.Sector.str.lower()) & F.NON_SECTORS                 # Sovereign / Others left out
        for (d, k), grp in long.groupby(["Fortnight", "Kind"]):
            tot = round(grp.Value.sum(), 3)
            assert seen.setdefault((d, k), tot) == tot, (d, k)                  # overlapping files agree
        hist = F.merge_history(hist, long)
    assert F.fortnights(hist) == ["2026-07-15", "2026-07-31", "2026-08-31", "2026-09-15", "2026-09-30",
                                  "2026-10-15", "2026-10-31"]
    rot = F.rotation(hist)
    assert len(rot) == 22 and rot.Basis.iloc[0] == "pct" and rot.Latest_Date.iloc[0] == "2026-10-31"
    assert set(rot.Quadrant) <= set(F.QUADRANTS)
    assert rot.Latest_Pct.notna().all() and rot.Change_Pct.notna().all()
    # the whole app sector list in the repo's fallback map finds a home in the uploaded sectors
    import engine as E
    app = sorted(set(E.SECTOR_OF.values()))
    mp = F.match_sectors(app, rot.Sector.tolist())
    assert all(mp.values()), [a for a, u in mp.items() if u is None]


def test_provenance_names_the_excel_column_and_checks_the_grand_total():
    path = os.path.join(DATA, "fpi_2026-10-31.xlsx")
    p = _parse_real(path)
    prov = F.nsdl_provenance(p, "Equity", "oct31.xlsx")
    col = dict(zip(prov["Block in the file"], prov["Excel column"]))
    assert col["Net Investment October 16-31, 2026"] == "AY"           # the Equity column the user selected in Excel
    assert col["Net Investment October 01-15, 2026"] == "AA"
    assert (prov["Check"] == "OK").all()
    lg = F.nsdl_long(p, "Equity", file_name="oct31.xlsx")
    assert lg.Source.str.contains(r"oct31\.xlsx \| Net Investment October 16-31, 2026 \| IN INR Cr\. \| Equity \| AY\d+$").any()


def test_sector_detail_gives_months_and_run_with_sources(tmp_path):
    hist = pd.DataFrame(columns=F.HISTORY_COLS)
    for n in ("fpi_2026-09-30.xlsx", "fpi_2026-10-31.xlsx"):
        hist = F.merge_history(hist, F.nsdl_long(_parse_real(os.path.join(DATA, n)), "Equity", file_name=n))
    sec = "Information Technology"
    f, mo = F.sector_detail(hist, sec)
    assert list(f.Fortnight_end) == sorted(f.Fortnight_end, reverse=True)
    assert f.Source.str.contains("AY|AA|AM").all() and f.Period.str.contains("2026").all()
    assert set(mo.columns) >= {"Month", "Net_Cr", "Fortnights", "Complete"}
    assert abs(mo.Net_Cr.sum() - f.Net_Cr.sum()) < 0.2                   # months add up to the fortnights
    flow = F.flows_table(hist).loc[sec]
    assert abs(f.Net_Cr.sum() - flow.sum()) < 0.2


def test_undo_window_is_seven_days_and_only_for_recent_saves():
    h = pd.DataFrame([
        {"Fortnight": "2026-10-15", "Sector": "A", "Value": 1.0, "Kind": "flow", "Source": "", "SavedAt": "2026-12-10"},
        {"Fortnight": "2026-10-31", "Sector": "A", "Value": 2.0, "Kind": "flow", "Source": "", "SavedAt": "2026-12-18"},
        {"Fortnight": "2026-09-30", "Sector": "A", "Value": 3.0, "Kind": "flow", "Source": "", "SavedAt": ""}])
    today = "2026-12-21"
    assert F.undoable_fortnights(h, today) == ["2026-10-31"]
    out = F.undo_recent(h, ["2026-10-15", "2026-10-31", "2026-09-30"], today)
    assert sorted(out.Fortnight) == ["2026-09-30", "2026-10-15"]        # old and un-dated rows cannot be undone
    assert F.undoable_fortnights(h, "2026-12-26") == []                # window closed after 7 days


def test_history_keeps_source_and_saved_at_on_roundtrip(tmp_path):
    lg = F.nsdl_long(_parse_real(os.path.join(DATA, "fpi_2026-10-31.xlsx")), "Equity", file_name="x.xlsx").assign(SavedAt="2026-12-21")
    F.save_history(str(tmp_path), lg)
    back = F.load_history(str(tmp_path))
    assert back.Source.str.len().gt(0).all() and (back.SavedAt == "2026-12-21").all()
