import pandas as pd

import engine as E
import market as M
import nse_holidays as H


def test_one_to_ten_split_is_detected():
    g = pd.DataFrame({"PREV_CLOSE": [1000, 100.0], "CLOSE_PRICE": [1000, 101.0]})
    assert E._split_ratio(g)[1] == 0.1


def test_no_same_day_target_before_the_fill():
    h = pd.DataFrame({"Date": pd.to_datetime(["2026-12-01", "2026-12-02"]), "Symbol": "X", "PREV_CLOSE": [100, 100],
                      "OPEN_PRICE": [100, 111], "HIGH_PRICE": [101, 112], "LOW_PRICE": [99, 99],
                      "CLOSE_PRICE": [100, 100]})
    log = pd.DataFrame([dict(run_date="2026-12-01", symbol="X", ver=E.SCORE_VERSION, price=100, entry=100, sl=90,
                             t1=110, t2=120, t3=130, signal="Accumulation")])
    assert E.outcome_dashboard(h, log).status.iloc[0] == "Open"


def test_holidays_2027():
    assert H.coverage_warning("2027-01-05") == ""
    assert H.valid_until("2027-03-09", 1) == "2027-03-11"


def test_new_listing_is_listed_but_never_a_signal():
    days = pd.bdate_range("2026-10-01", periods=60)

    def bars(sym, d):
        return pd.DataFrame({"Date": d, "Symbol": sym, "SERIES": "EQ", "PREV_CLOSE": 100.0, "OPEN_PRICE": 100.0,
                             "HIGH_PRICE": 102.0, "LOW_PRICE": 99.0, "CLOSE_PRICE": 101.0, "TTL_TRD_QNTY": 2e6,
                             "DELIV_QTY": 1e6, "DELIV_PER": 50.0, "TURNOVER_LACS": 2000.0, "NO_OF_TRADES": 5000,
                             "AVG_PRICE": 100.5})

    for k in (1, 4, 10):
        scr = E.compute_screener(pd.concat([bars("OLD", days), bars("NEWCO", days[-k:])]), (), 5.0, {})
        row = scr.set_index("Symbol").loc["NEWCO"]
        assert row.Signal == "Insufficient data" and row.Fresh == "None" and not row.Actionable
        assert not row.Plan_Valid and pd.isna(row.Ret_1M)


def test_small_bonus_is_detected():
    g = pd.DataFrame({"PREV_CLOSE": [100, 80.0], "CLOSE_PRICE": [100, 80.0]})
    assert E._split_ratio(g)[1] == 0.8


def test_live_price_overrides_history():
    h = pd.DataFrame({"^NSEI": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-29", "2026-12-30"]))
    live = pd.DataFrame({"^NSEI": [5.0]}, index=pd.to_datetime(["2026-12-30"]))
    assert list(M.overlay(h, live)["^NSEI"]) == [1.0, 5.0]
