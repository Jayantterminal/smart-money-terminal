import json
import os

import pandas as pd

import engine as E
import snapshot as S


def _scr(hist):
    scr = E.compute_screener(hist, (), 5.0, {})
    scr = E.reentry_stats(scr, pd.Timestamp(hist.Date.max()), pd.DataFrame())
    return E.add_company(scr, {})


def _save(tmp_path, hist, scr, **over):
    h = hist[hist.Symbol.isin(scr.Symbol)].copy()
    h["Date"] = h["Date"].dt.strftime("%Y-%m-%d")
    nifty = pd.DataFrame({"Date": ["2026-12-17", "2026-12-18"], "Close": [25000.5, 25100.25]})
    meta = {"asof": "2026-12-18", "run_at_ist": "2026-12-18 19:40", "info": {"days": 65}, "stats": {"regime": "Neutral"},
            "breadth": {"breadth_pct_50": 51.2}, "nifty_snap": {"price": 25100.25}, "fiidii": None}
    return S.save_snapshot(str(tmp_path), scr, h, E.compute_10d_bhavcopy(hist, {}), pd.DataFrame(),
                           pd.DataFrame(), nifty, {**meta, **over})


def test_roundtrip_keeps_values_types_and_text_none(hist, tmp_data, tmp_path):
    scr = _scr(hist)
    _save(tmp_path, hist, scr)
    snap = S.load_snapshot(str(tmp_path))
    assert snap is not None
    got = snap["scr"]
    assert len(got) == len(scr) and set(got.Symbol) == set(scr.Symbol)
    assert got.Plan_Valid.dtype == bool and got.Actionable.dtype == bool
    assert (got.Fresh == scr.Fresh).all()                      # "None" stays the text "None", not NaN
    assert got.Fresh.isin(["None"] + list(E.FRESH_SET)).all()
    assert got.Price.round(2).equals(scr.Price.round(2))
    assert got.attrs["stats"]["regime"] == "Neutral"
    assert pd.api.types.is_datetime64_any_dtype(snap["hist"]["Date"])
    assert snap["meta"]["breadth"]["breadth_pct_50"] == 51.2
    # the app's own detail code works on the reloaded history
    sv = E.symbol_view(snap["hist"], "ACC00")
    assert len(sv) > 20


def test_missing_or_partial_snapshot_is_rejected(hist, tmp_data, tmp_path):
    assert S.load_snapshot(str(tmp_path)) is None                      # nothing written yet
    scr = _scr(hist)
    _save(tmp_path, hist, scr)
    assert S.load_snapshot(str(tmp_path)) is not None
    # a truncated data file (half-written upload) must not be shown
    p = os.path.join(S.snapshot_dir(str(tmp_path)), "screener.csv.gz")
    pd.DataFrame({"Symbol": ["X"]}).to_csv(p, index=False, compression="gzip")
    assert S.load_snapshot(str(tmp_path)) is None


def test_wrong_schema_rejected(hist, tmp_data, tmp_path):
    _save(tmp_path, hist, _scr(hist))
    mp = os.path.join(S.snapshot_dir(str(tmp_path)), "meta.json")
    m = json.load(open(mp))
    m["schema"] = 99
    json.dump(m, open(mp, "w"))
    assert S.load_snapshot(str(tmp_path)) is None


def test_mtime_key_and_age(hist, tmp_data, tmp_path):
    assert S.meta_mtime(str(tmp_path)) == 0.0
    _save(tmp_path, hist, _scr(hist))
    assert S.meta_mtime(str(tmp_path)) > 0
    assert S.snapshot_age_days({"asof": "2026-12-18"}, today="2026-12-21") == 3
    assert S.snapshot_age_days({}) is None


def test_snapshot_is_small(hist, tmp_data, tmp_path):
    _save(tmp_path, hist, _scr(hist))
    total = sum(os.path.getsize(os.path.join(S.snapshot_dir(str(tmp_path)), f)) for f in os.listdir(S.snapshot_dir(str(tmp_path))))
    assert total < 3_000_000


def test_snapshot_checksum_rejects_modified_file(hist, tmp_data, tmp_path):
    scr = _scr(hist)
    _save(tmp_path, hist, scr)
    p = os.path.join(S.snapshot_dir(str(tmp_path)), "nifty.csv.gz")
    with open(p, "ab") as f:
        f.write(b"tamper")
    assert S.load_snapshot(str(tmp_path)) is None
