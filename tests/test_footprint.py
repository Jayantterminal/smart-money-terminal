import numpy as np
import pandas as pd

import footprint as FP
from conftest import make_hist


def _scr(hist):
    syms = sorted(hist.Symbol.unique())
    return pd.DataFrame({"Symbol": syms, "Company": syms, "Sector": ["Metals"] * 6 + ["Other"] * (len(syms) - 6),
                         "Net_Flow_1M": [40.0 if s.startswith("ACC") else 0.0 for s in syms],
                         "Deliv_Qty_X": [1.6 if s.startswith("ACC") else 1.0 for s in syms],
                         "Buy_Weeks": [4 if s.startswith("ACC") else 0 for s in syms], "Signal": "Accumulation"})


def test_delivery_money_marks_the_accumulators():
    h = make_hist(n_days=80)
    m = FP.delivery_money(h).set_index("Symbol")
    assert m.loc[[f"ACC0{i}" for i in range(6)], "Net_Deliv_Cr"].mean() > m.loc[[f"STK{i}" for i in range(10, 30)], "Net_Deliv_Cr"].mean()
    h2 = h.copy()
    last5 = sorted(h2.Date.unique())[-5:]
    h2.loc[(h2.Symbol == "STK10") & h2.Date.isin(last5), "TTL_TRD_QNTY"] *= 3
    assert FP.delivery_money(h2).set_index("Symbol").loc["STK10", "Vol_X"] > 2.0     # volume jump in the last 5 sessions


def test_split_day_is_not_counted_as_a_move():
    h = make_hist(n_days=40, n_sym=2, n_acc=0)
    h = h.copy()
    idx = h[h.Symbol == "STK01"].index[-3]
    h.loc[idx:, "CLOSE_PRICE"] = h.loc[idx:, "CLOSE_PRICE"] * 0.5      # 2-for-1 split without adjustment
    base = FP.delivery_money(make_hist(n_days=40, n_sym=2, n_acc=0)).set_index("Symbol").loc["STK01", "Net_Deliv_Cr"]
    after = FP.delivery_money(h).set_index("Symbol").loc["STK01", "Net_Deliv_Cr"]
    assert abs(after) < abs(base) + 200          # the -50% day did not become a huge 'down day' of delivered value


def test_deals_log_dedupes_and_summarises(tmp_path):
    p = str(tmp_path / "deals_log.csv")
    d = pd.DataFrame([["18-Dec-2026", "AAA", "BIG FUND", "BUY", 1000, 100.0, 5.0, "Bulk"],
                      ["18-Dec-2026", "AAA", "OTHER", "SELL", 1000, 100.0, 1.0, "Block"]], columns=FP.DEAL_COLS)
    FP.update_deals_log(p, d)
    n = FP.update_deals_log(p, d)                 # same day twice
    assert n == 2
    s = FP.deal_summary(FP.load_deals_log(p), "2026-12-19").set_index("Symbol")
    assert s.loc["AAA", "Deal_Net_Cr"] == 4.0 and s.loc["AAA", "Top_Buyer"] == "BIG FUND"


def test_footprint_counts_signals_and_drilldown_concentrates():
    h = make_hist(n_days=80)
    scr = _scr(h)
    log = pd.DataFrame([["2026-12-17", "ACC00", "BIG FUND", "BUY", 1, 1.0, 12.0, "Bulk"]], columns=FP.DEAL_COLS)
    ins = pd.DataFrame([["x", "ACC01", "P", "Promoter", "BUY", 10, 0.5, ""]],
                       columns=["Date", "Symbol", "Person", "Category", "Buy_Sell", "Qty", "Value_Cr", "Mode"])
    fp = FP.build_footprint(scr, h, log, ins)
    r = fp.set_index("Symbol")
    assert r.loc["ACC00", "Signals"] >= 4 and "bulk/block net buy" in r.loc["ACC00", "Why"]
    assert r.loc["ACC01", "Signals"] > r.loc["STK10", "Signals"]
    dd = FP.sector_drilldown(fp, ["Metals"])
    assert dd["n"] == 6 and dd["table"]["Share_%"].sum() <= 100.5 and dd["verdict"]


def test_continuous_buying_breaks_on_a_gap_or_a_sell():
    rows = []
    for d, a, b in (("2026-07-15", 5, 5), ("2026-07-31", 5, 5), ("2026-08-31", 5, 5), ("2026-09-15", 5, -1), ("2026-09-30", 5, 5)):
        rows += [{"Fortnight": d, "Sector": "A", "Value": a, "Kind": "flow"}, {"Fortnight": d, "Sector": "B", "Value": b, "Kind": "flow"}]
    cb = FP.continuous_buying(pd.DataFrame(rows)).set_index("Sector")
    assert cb.loc["B", "Streak"] == 1                      # sell on 09-15 ends the run
    assert cb.loc["A", "Streak"] == 3 and bool(cb.loc["A", "Gap_Before"])   # 07-31 -> 08-31 is a 31-day hole


def test_tv_sectors_fill_only_unknown_stocks(tmp_path, monkeypatch):
    import engine as E
    import extdata as X
    js = {"data": [{"d": ["AAA", "Finance"]}, {"d": ["BBB", "Technology Services"]}, {"d": ["CCC", "Miscellaneous"]}]}
    assert X.parse_tv_sectors(js) == {"AAA": "Financial Services", "BBB": "Information Technology"}
    monkeypatch.setattr(E, "DATA_DIR", str(tmp_path))
    pd.DataFrame({"Symbol": ["AAA", "BBB"], "Sector": ["Financial Services", "Information Technology"]}).to_csv(tmp_path / "sector_extra.csv", index=False)
    monkeypatch.setattr(E, "fetch_universe_info", lambda force=False: pd.DataFrame({"Symbol": ["AAA"], "Company": ["A"], "Industry": ["Healthcare"]}))
    m = E.fetch_sector_map()
    assert m["AAA"] == "Healthcare" and m["BBB"] == "Information Technology"      # NSE wins, TV fills the gap


def test_index_table_returns_and_relative_strength():
    import market as M
    idx = pd.bdate_range(end="2026-12-18", periods=120)
    closes = pd.DataFrame({"^NSEI": np.linspace(100, 110, 120), "^CNXIT": np.linspace(100, 130, 120),
                           "^BSESN": np.linspace(100, 105, 10).tolist() + [105] * 110}, index=idx)
    t = M.index_table(closes).set_index("Index")
    assert set(t.index) == {"Nifty 50", "Nifty IT", "Sensex"}            # only the ones present
    assert t.loc["Nifty IT", "Ret_1M"] > t.loc["Nifty 50", "Ret_1M"] and t.loc["Nifty IT", "RS_1M"] > 0
    assert t.loc["Nifty 50", "RS_1M"] == 0
    cut = M.index_table(closes, asof="2026-12-01").set_index("Index")
    assert cut.loc["Nifty 50", "Last"] < t.loc["Nifty 50", "Last"]       # bars after asof are ignored
