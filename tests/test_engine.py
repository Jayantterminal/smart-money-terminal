import numpy as np
import pandas as pd

import engine as E
import nse_holidays as H


def _screen(hist):
    sector = {f"ACC{i:02d}": "Metals" for i in range(6)}
    return E.compute_screener(hist, (), 5.0, sector)


def test_screener_runs_and_has_expected_columns(hist, tmp_data):
    scr = _screen(hist)
    assert len(scr) > 30
    for c in ["Symbol", "Score", "Signal", "Entry", "SL", "T1", "T2", "T3", "Plan_Valid", "Actionable",
              "Valid_Until", "Tier_Note", "Plan_Status", "Risk_Pct", "RR_Net"]:
        assert c in scr.columns, c
    assert scr.Score.between(0, 100).all()


def test_plan_levels_are_ordered_for_valid_plans(hist, tmp_data):
    scr = _screen(hist)
    ok = scr[scr.Plan_Valid]
    assert len(ok) > 0
    assert (ok.SL < ok.Entry).all()
    assert (ok.Entry < ok.T1).all() and (ok.T1 < ok.T2).all() and (ok.T2 < ok.T3).all()
    assert (ok.Entry_Low <= ok.Entry).all() and (ok.Entry <= ok.Entry_High).all()
    assert (ok.Risk_Pct <= E.PLAN_MAX_RISK_PCT + 1e-9).all()
    assert (ok.RR_Net >= E.PLAN_MIN_RR_NET).all()


def test_actionable_implies_signal_and_zone(hist, tmp_data):
    scr = _screen(hist)
    a = scr[scr.Actionable]
    assert a.Signal.isin(E.ACC_SIGNALS).all()
    assert (a.Entry_Status == "In zone").all()
    assert a.Plan_Valid.all()


def test_signal_cap_respected(hist, tmp_data):
    scr = _screen(hist)
    n_sig = int(scr.Signal.isin(E.ACC_SIGNALS).sum())
    assert n_sig <= E.MAX_SIGNALS_MAX


def test_tier_note_is_filled_for_signals(hist, tmp_data):
    scr = _screen(hist)
    sig = scr[scr.Signal.isin(E.ACC_SIGNALS)]
    assert (sig.Tier_Note.astype(str).str.len() > 0).all()
    strong = scr[scr.Signal == "Strong Accumulation"]
    assert (strong.Tier_Note == "Passed every Strong check").all()


def test_tier_note_explains_high_score_that_is_not_strong():
    row = pd.DataFrame([{
        "Signal": "Accumulation", "Score": 90, "Net_Flow_1M": 24.0, "Buy_Weeks": 2, "Deliv_Val_X_Adj": 1.8,
        "Stage": "Base (not moved)", "Gate_Fail": ""}])
    note = E._tier_notes(row, 65, "Neutral", 10)[0]
    assert note.startswith("Not Strong")
    assert "net flow 24%" in note and "2/4 buy weeks" in note


def test_tier_note_explains_blocked_high_score():
    row = pd.DataFrame([{
        "Signal": "Neutral", "Score": 72, "Net_Flow_1M": 20.0, "Buy_Weeks": 3, "Deliv_Val_X_Adj": 1.6,
        "Stage": "Base (not moved)", "Gate_Fail": "turnover,below_50dma"}])
    note = E._tier_notes(row, 65, "Neutral", 10)[0]
    assert "Score 72 but" in note and "low turnover" in note and "below 50 DMA" in note


def test_plan_status_is_english(hist, tmp_data):
    scr = _screen(hist)
    bad = scr.Plan_Status.str.contains(r"\b(?:hai|ka wait|neeche|upar|dobara|karo)\b", regex=True)
    assert not bad.any()


def test_valid_until_skips_weekend_and_holiday():
    # Fri 2026-12-18 -> 5 sessions: Mon 21, Tue 22, Wed 23, Thu 24, (Fri 25 = Christmas holiday) -> Mon 28
    assert H.valid_until("2026-12-18", 5) == "2026-12-28"
    # no holiday in the way: Fri 2026-12-04 -> Fri 2026-12-11
    assert H.valid_until("2026-12-04", 5) == "2026-12-11"
    # Diwali Balipratipada Tue 2026-11-10 is skipped
    assert H.valid_until("2026-11-06", 2) == "2026-11-11"


def test_valid_until_uses_extra_csv(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("date\n2027-03-10\n")
    hol = H.load_holidays(str(p))
    assert pd.Timestamp("2027-03-10") in hol
    assert H.valid_until("2027-03-09", 1, hol) == "2027-03-11"


def test_holiday_coverage_warning():
    assert H.coverage_warning("2026-06-01") == ""
    assert "incomplete" in H.coverage_warning("2028-06-01")


def test_company_column_falls_back_to_symbol(hist, tmp_data):
    scr = _screen(hist)
    out = E.add_company(scr, {"ACC00": "Acme Corp Ltd"})
    assert out.loc[out.Symbol == "ACC00", "Company"].iloc[0] == "Acme Corp Ltd"
    assert out.loc[out.Symbol == "STK10", "Company"].iloc[0] == "STK10"


def test_universe_parse_and_cache(tmp_data, monkeypatch):
    csv = ("Company Name,Industry,Symbol,Series,ISIN Code\n" +
           "".join(f"Co {i} Ltd,Metals,SYM{i},EQ,INE{i:05d}\n" for i in range(250)))

    class R:
        status_code = 200
        text = csv

    monkeypatch.setattr(E.requests, "get", lambda *a, **k: R())
    E._UNI_MEMO.clear()
    df = E.fetch_universe_info(force=True)
    assert len(df) == 250 and df.Company.iloc[0] == "Co 0 Ltd"
    assert E.fetch_sector_map()["SYM5"] == "Metals"
    # network dies -> the cached file still answers
    def boom(*a, **k):
        raise RuntimeError("blocked")
    monkeypatch.setattr(E.requests, "get", boom)
    E._UNI_MEMO.clear()
    assert len(E.fetch_universe_info(force=True)) == 250
    assert E.fetch_company_map()["SYM7"] == "Co 7 Ltd"
    E._UNI_MEMO.clear()


def test_log_signals_and_reentry_roundtrip(hist, tmp_data):
    scr = _screen(hist)
    asof = pd.Timestamp(hist.Date.max())
    scr = E.reentry_stats(scr, asof, pd.DataFrame())
    assert {"Signal_Age", "New_Signal", "Reentry"}.issubset(scr.columns)
    n = E.log_signals(scr, asof)
    assert n == int(scr.Signal.isin(E.ACC_SIGNALS).sum())
    log = E.load_signal_log()
    assert len(log) == n
    assert (log["ver"] == E.SCORE_VERSION).all()


def test_compute_10d_bhavcopy(hist):
    b = E.compute_10d_bhavcopy(hist, {})
    assert len(b) > 30 and b.Activity_Score.between(0, 100).all()


def test_10d_table_adjusts_for_a_split_inside_the_window():
    from conftest import make_hist
    h = make_hist(n_days=40, n_sym=3, n_acc=0)
    sym = h.Symbol.iloc[0]
    m = (h.Symbol == sym)
    days = sorted(h.Date.unique())
    cut = days[-8]                                   # 2-for-1 split 8 sessions ago
    pre = m & (h.Date < cut)
    # post-split: prices halve and NSE's PREV_CLOSE on the ex-date is already adjusted
    post = m & (h.Date >= cut)
    for c in ("OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "PREV_CLOSE"):
        h.loc[post, c] = h.loc[post, c] / 2
    ex = m & (h.Date == cut)
    prev_actual = float(h.loc[m & (h.Date == days[-9]), "CLOSE_PRICE"].iloc[0])
    h.loc[ex, "PREV_CLOSE"] = prev_actual / 2
    out = E.compute_10d_bhavcopy(h).set_index("Symbol")
    assert abs(out.loc[sym, "Ret_1M"]) < 35 and abs(out.loc[sym, "Ret_10D"]) < 30   # not about -50%


def test_log_gaps_and_backfill(tmp_data, monkeypatch):
    import pandas as pd
    from conftest import make_hist
    hist = make_hist(n_days=80)
    dates = sorted(pd.to_datetime(hist.Date.unique()))
    d_first, d_missing, d_last = dates[-6], dates[-4], dates[-2]
    rows = [{"run_date": str(d.date()), "symbol": "X", "signal": "Accumulation"} for d in (d_first, d_last)]
    pd.DataFrame(rows).to_csv(E.SIGNALS_CSV, index=False)
    assert E.log_gaps(hist.Date.unique()) == [str(dates[-5].date()), str(d_missing.date()), str(dates[-3].date()), str(dates[-1].date())]
    filled = E.backfill_signal_log(hist, {}, 5.0, max_days=5)
    assert set(filled) <= {str(dates[-5].date()), str(d_missing.date()), str(dates[-3].date()), str(dates[-1].date())} and filled
    assert set(filled).isdisjoint(set(E.log_gaps(hist.Date.unique())))
