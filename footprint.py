"""footprint.py - where did the big money leave its footprints?

Only fast signals are used (nothing quarterly):
  * net delivered VALUE on up days minus down days over the last ~21 sessions (Rs Cr)  <- from the bhavcopy
  * volume rising (last 5 sessions vs the 20 before)
  * delivered quantity above its own 3-month level (engine's Deliv_Qty_X)
  * bulk / block deals: net buy value over the last 30 days (data/deals_log.csv, built by the daily job)
  * insider / promoter net buying (last 7 days)
  * buying weeks in a row (engine's Buy_Weeks)

The number of agreeing signals is the confidence. Delivery cannot tell WHO bought: it is a footprint, not a name.

Also here: sector drill-down (which 2-3 stocks carry a sector's money) and the "continuous FPI buying" sector check
on the fortnightly history.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DEALS_LOG = "deals_log.csv"
DEAL_COLS = ["Date", "Symbol", "Client", "Buy_Sell", "Qty", "Price", "Value_Cr", "Deal_Type"]
KEEP_DAYS = 120
MOVE_THR = 0.5          # % close-to-close move that makes a day "up" / "down" (same as engine.MOVE_THR)
MAX_DAY_MOVE = 30.0     # larger moves are splits / bonus / data errors, not trading days

SIGNAL_LABELS = {"flow": "net delivery buying", "volume": "volume rising", "deliv": "delivery above normal",
                 "deals": "bulk/block net buy", "insider": "insider buying", "weeks": "3+ weeks of buying"}


# ----------------------------------------------------------------------------- deal log (built by the daily job)
def _iso(dates) -> pd.Series:
    s = pd.Series(dates).astype(str).str.strip()
    d = pd.to_datetime(s, format="%d-%b-%Y", errors="coerce")
    miss = d.isna()
    if miss.any():
        d[miss] = pd.to_datetime(s[miss], errors="coerce")
    return d


def load_deals_log(path: str) -> pd.DataFrame:
    try:
        d = pd.read_csv(path)
        if set(DEAL_COLS).issubset(d.columns):
            d["Date"] = pd.to_datetime(d["Date"], errors="coerce")
            return d.dropna(subset=["Date"])[DEAL_COLS].reset_index(drop=True)
    except Exception:
        pass
    return pd.DataFrame(columns=DEAL_COLS)


def update_deals_log(path: str, deals: pd.DataFrame, keep_days: int = KEEP_DAYS) -> int:
    """Append today's bulk / block deals to the log (same deal twice is stored once). Returns rows in the log."""
    old = load_deals_log(path)
    if deals is not None and not deals.empty and set(DEAL_COLS).issubset(deals.columns):
        new = deals[DEAL_COLS].copy()
        new["Date"] = _iso(new["Date"].values).values
        new = new.dropna(subset=["Date"])
        allr = pd.concat([old, new], ignore_index=True)
    else:
        allr = old
    if allr.empty:
        return 0
    allr["Date"] = pd.to_datetime(allr["Date"])
    allr = allr.drop_duplicates(["Date", "Symbol", "Client", "Buy_Sell", "Qty", "Price", "Deal_Type"])
    allr = allr[allr["Date"] >= allr["Date"].max() - pd.Timedelta(days=keep_days)]
    allr = allr.sort_values(["Date", "Symbol"]).reset_index(drop=True)
    allr["Date"] = allr["Date"].dt.strftime("%Y-%m-%d")
    allr.to_csv(path, index=False)
    return len(allr)


# ----------------------------------------------------------------------------- per-signal tables
def delivery_money(hist: pd.DataFrame, sessions: int = 21) -> pd.DataFrame:
    """Per symbol: Net_Deliv_Cr (delivered value on up days minus down days, last `sessions`) and Vol_X
    (average volume of the last 5 sessions / the 20 before)."""
    cols = ["Symbol", "Net_Deliv_Cr", "Vol_X"]
    if hist is None or hist.empty:
        return pd.DataFrame(columns=cols)
    h = hist[["Symbol", "Date", "CLOSE_PRICE", "DELIV_QTY", "TTL_TRD_QNTY"]].copy()
    h["Date"] = pd.to_datetime(h["Date"])
    h = h.sort_values(["Symbol", "Date"])
    days = sorted(h.Date.unique())
    if len(days) < 8:
        return pd.DataFrame(columns=cols)
    last = set(days[-sessions:])
    h["ret"] = h.groupby("Symbol")["CLOSE_PRICE"].pct_change() * 100
    h["dv"] = pd.to_numeric(h["DELIV_QTY"], errors="coerce") * h["CLOSE_PRICE"] / 1e7
    ok = h["ret"].abs() <= MAX_DAY_MOVE
    w = h[h.Date.isin(last) & ok & h["dv"].notna()]
    up = w[w.ret > MOVE_THR].groupby("Symbol")["dv"].sum()
    dn = w[w.ret < -MOVE_THR].groupby("Symbol")["dv"].sum()
    net = up.sub(dn, fill_value=0.0).rename("Net_Deliv_Cr")
    v5 = h[h.Date.isin(set(days[-5:]))].groupby("Symbol")["TTL_TRD_QNTY"].mean()
    v20 = h[h.Date.isin(set(days[-25:-5]))].groupby("Symbol")["TTL_TRD_QNTY"].mean()
    vx = (v5 / v20).replace([np.inf, -np.inf], np.nan).rename("Vol_X")
    out = pd.concat([net, vx], axis=1).reset_index().rename(columns={"index": "Symbol"})
    out["Net_Deliv_Cr"] = out["Net_Deliv_Cr"].round(2)
    out["Vol_X"] = out["Vol_X"].round(2)
    return out[cols]


def deal_summary(log: pd.DataFrame, asof, days: int = 30) -> pd.DataFrame:
    """Per symbol over the last `days`: Deal_Net_Cr, Deal_Buy_Cr, Top_Buyer."""
    cols = ["Symbol", "Deal_Net_Cr", "Deal_Buy_Cr", "Top_Buyer"]
    if log is None or log.empty:
        return pd.DataFrame(columns=cols)
    d = log.copy()
    d["Date"] = pd.to_datetime(d["Date"], errors="coerce")
    d = d[d.Date >= pd.Timestamp(asof) - pd.Timedelta(days=days)]
    if d.empty:
        return pd.DataFrame(columns=cols)
    d["Value_Cr"] = pd.to_numeric(d["Value_Cr"], errors="coerce").fillna(0.0)
    d["buy"] = d["Buy_Sell"].astype(str).str.upper().str.startswith("B")
    buy = d[d.buy].groupby("Symbol")["Value_Cr"].sum().rename("Deal_Buy_Cr")
    sell = d[~d.buy].groupby("Symbol")["Value_Cr"].sum().rename("Deal_Sell_Cr")
    out = pd.concat([buy, sell], axis=1).fillna(0.0)
    out["Deal_Net_Cr"] = (out.Deal_Buy_Cr - out.Deal_Sell_Cr).round(2)
    tb = (d[d.buy].groupby(["Symbol", "Client"])["Value_Cr"].sum().reset_index()
          .sort_values("Value_Cr", ascending=False).drop_duplicates("Symbol").set_index("Symbol")["Client"])
    out["Top_Buyer"] = out.index.map(tb).fillna("")
    out["Deal_Buy_Cr"] = out["Deal_Buy_Cr"].round(2)
    return out.reset_index().rename(columns={"index": "Symbol"})[cols]


def insider_summary(insider: pd.DataFrame) -> pd.DataFrame:
    cols = ["Symbol", "Insider_Net_Cr"]
    if insider is None or insider.empty or "Buy_Sell" not in insider.columns:
        return pd.DataFrame(columns=cols)
    d = insider.copy()
    d["Value_Cr"] = pd.to_numeric(d["Value_Cr"], errors="coerce").fillna(0.0)
    sign = np.where(d["Buy_Sell"].astype(str).str.upper().str.contains("BUY|ACQ"), 1.0,
                    np.where(d["Buy_Sell"].astype(str).str.upper().str.contains("SELL|DISP|PLEDGE"), -1.0, 0.0))
    d["net"] = d["Value_Cr"] * sign
    out = d.groupby("Symbol")["net"].sum().round(2).rename("Insider_Net_Cr").reset_index()
    return out[cols]


# ----------------------------------------------------------------------------- the footprint table
def _label(n: int) -> str:
    return {6: "Very strong", 5: "Very strong", 4: "Strong", 3: "Good", 2: "Weak"}.get(n, "None" if n < 2 else "Very strong")


def build_footprint(scr: pd.DataFrame, hist: pd.DataFrame, deals_log: pd.DataFrame | None = None,
                    insider: pd.DataFrame | None = None, asof=None) -> pd.DataFrame:
    """One row per screened stock with every footprint signal, the count of agreeing signals and a readable 'why'."""
    if scr is None or scr.empty:
        return pd.DataFrame()
    asof = pd.Timestamp(asof if asof is not None else pd.to_datetime(hist.Date).max())
    keep = [c for c in ("Symbol", "Company", "Sector", "Price", "Signal", "Net_Flow_1M", "Deliv_Qty_X", "Buy_Weeks",
                        "Ret_1W", "Ret_1M", "Score") if c in scr.columns]
    fp = scr[keep].copy()
    for part in (delivery_money(hist), deal_summary(deals_log, asof), insider_summary(insider)):
        if not part.empty:
            fp = fp.merge(part, on="Symbol", how="left")
    for c, default in (("Net_Deliv_Cr", np.nan), ("Vol_X", np.nan), ("Deal_Net_Cr", 0.0), ("Deal_Buy_Cr", 0.0),
                       ("Insider_Net_Cr", 0.0), ("Net_Flow_1M", 0.0), ("Deliv_Qty_X", np.nan), ("Buy_Weeks", 0)):
        if c not in fp.columns:
            fp[c] = default
    if "Top_Buyer" not in fp.columns:
        fp["Top_Buyer"] = ""
    fp["Deal_Net_Cr"] = fp["Deal_Net_Cr"].fillna(0.0)
    fp["Insider_Net_Cr"] = fp["Insider_Net_Cr"].fillna(0.0)
    fp["Top_Buyer"] = fp["Top_Buyer"].fillna("")
    sig = pd.DataFrame({
        "flow": (fp["Net_Flow_1M"].fillna(0) >= 12) & (fp["Net_Deliv_Cr"].fillna(0) > 0),
        "volume": fp["Vol_X"].fillna(0) >= 1.3,
        "deliv": fp["Deliv_Qty_X"].fillna(0) >= 1.25,
        "deals": fp["Deal_Net_Cr"] >= 1.0,
        "insider": fp["Insider_Net_Cr"] > 0,
        "weeks": fp["Buy_Weeks"].fillna(0) >= 3,
    })
    fp["Signals"] = sig.sum(axis=1).astype(int)
    fp["Footprint"] = fp["Signals"].map(_label)
    fp["Why"] = [", ".join(SIGNAL_LABELS[k] for k in sig.columns if row[k]) or "-" for _, row in sig.iterrows()]
    return fp.sort_values(["Signals", "Net_Deliv_Cr"], ascending=False).reset_index(drop=True)


# ----------------------------------------------------------------------------- sector drill-down
def sector_drilldown(fp: pd.DataFrame, sectors, top_n: int = 3) -> dict:
    """For the stocks of one sector: each stock's share of the sector's net delivery money (only stocks with net
    buying share it), the top-N concentration and a plain verdict."""
    d = fp[fp["Sector"].isin(list(sectors))].copy() if not fp.empty else fp.copy()
    if d.empty:
        return {"table": d, "n": 0, "top_share": np.nan, "verdict": "No stocks in this sector."}
    pos = d["Net_Deliv_Cr"].clip(lower=0).fillna(0.0)
    tot = float(pos.sum())
    d["Share_%"] = (pos / tot * 100).round(1) if tot > 0 else 0.0
    d = d.sort_values(["Share_%", "Signals"], ascending=False).reset_index(drop=True)
    d["Cum_%"] = d["Share_%"].cumsum().round(1)
    n_buy = int((pos > 0).sum())
    top_share = float(d["Share_%"].head(top_n).sum())
    if tot <= 0:
        verdict = "No net delivery buying in this sector's stocks over the last month."
    elif n_buy >= top_n + 2 and top_share >= 60:
        verdict = (f"Concentrated: {n_buy} of {len(d)} stocks show net buying, and the top {top_n} carry "
                   f"{top_share:.0f}% of it.")
    elif n_buy <= top_n:
        verdict = f"Only {n_buy} of {len(d)} stocks show net buying: the money is in few names."
    else:
        verdict = (f"Broad: {n_buy} of {len(d)} stocks show net buying; the top {top_n} carry only {top_share:.0f}%.")
    return {"table": d, "n": len(d), "n_buying": n_buy, "top_share": top_share, "verdict": verdict}


# ----------------------------------------------------------------------------- continuous sector buying (NSDL)
def continuous_buying(hist: pd.DataFrame, max_gap_days: int = 20) -> pd.DataFrame:
    """Per sector, the current run of fortnights with positive net flow (counted back from the latest fortnight).
    A calendar gap above `max_gap_days` between two saved fortnights ends the run (a missing report must not be
    counted as buying). Months = fortnights / 2."""
    cols = ["Sector", "Streak", "Months", "Total_Cr", "Since", "Latest_Date", "Gap_Before"]
    flows = hist[hist["Kind"] == "flow"] if hist is not None and not hist.empty and "Kind" in hist.columns else None
    if flows is None or flows.empty:
        return pd.DataFrame(columns=cols)
    piv = flows.pivot_table(index="Sector", columns="Fortnight", values="Value", aggfunc="sum")
    dates = sorted(piv.columns)
    rows = []
    for sec, r in piv.iterrows():
        streak, total, since, gap = 0, 0.0, "", False
        prev_d = None
        for d in reversed(dates):
            v = r.get(d)
            if pd.isna(v) or v <= 0:
                break
            if prev_d is not None and (pd.Timestamp(prev_d) - pd.Timestamp(d)).days > max_gap_days:
                gap = True
                break
            streak += 1
            total += float(v)
            since, prev_d = d, d
        rows.append({"Sector": sec, "Streak": streak, "Months": round(streak / 2, 1), "Total_Cr": round(total, 0),
                     "Since": since, "Latest_Date": dates[-1], "Gap_Before": gap})
    return pd.DataFrame(rows, columns=cols).sort_values(["Streak", "Total_Cr"], ascending=False).reset_index(drop=True)
