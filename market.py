"""
market.py - Real index data (Yahoo Finance) for Nifty trend, 20/50/200 DMA and relative strength.
Replaces the old 'Nifty proxy' (median stock price), which was meaningless.
v10: retry on Yahoo failure; snapshot() can be cut at the bhavcopy as-of date so the
     Nifty trend and the stock data refer to the SAME session.
"""
from __future__ import annotations

import time

import numpy as np
from datetime import datetime, timedelta, timezone

import pandas as pd

import nse_holidays as H


def fetch_index(symbol: str = "^NSEI", period: str = "2y", retries: int = 2) -> pd.DataFrame:
    """Daily closes -> DataFrame[Date, Close]. Empty frame if Yahoo is unreachable."""
    empty = pd.DataFrame(columns=["Date", "Close"])
    try:
        import yfinance as yf
    except Exception:
        return empty
    for attempt in range(retries):
        try:
            df = yf.download(symbol, period=period, interval="1d", auto_adjust=True,
                             progress=False, threads=False)
            if df is None or df.empty:
                time.sleep(1.5)
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            out = df[["Close"]].dropna().reset_index()
            out.columns = ["Date", "Close"]
            out["Date"] = pd.to_datetime(out["Date"]).dt.tz_localize(None).dt.normalize()
            return out.sort_values("Date").reset_index(drop=True)
        except Exception:
            time.sleep(1.5)
    return empty


# 1M / 3M look-back in sessions, the same as engine.py's stock returns (c[-1] / c[-21], c[-1] / c[-63])
M1, M3 = 20, 62

_NSE_INDEX_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{:%d%m%Y}.csv"


def nse_nifty_close(day) -> float:
    """Official Nifty 50 close of one session from NSE's daily index file. NaN if unavailable."""
    try:
        import io
        import requests
        from engine import HEADERS           # the same headers that work for the bhavcopy download
        r = requests.get(_NSE_INDEX_URL.format(pd.Timestamp(day)), headers=HEADERS, timeout=10)
        r.raise_for_status()
        t = pd.read_csv(io.StringIO(r.text))
        t.columns = [str(c).strip() for c in t.columns]
        row = t[t["Index Name"].astype(str).str.strip().str.lower() == "nifty 50"]
        return float(row["Closing Index Value"].iloc[0])
    except Exception:
        return float("nan")


def fill_from_nse(df: pd.DataFrame, sessions, last: int = 10) -> pd.DataFrame:
    """Yahoo can lag the bhavcopy by a day or two. Add the recent stock-data sessions it lacks from NSE's own file.
    Nothing is added to an empty frame (a few NSE rows cannot replace two years of history)."""
    if df is None or df.empty:
        return df
    have = set(pd.to_datetime(df["Date"]))
    rows = []
    for d in sorted(pd.to_datetime(list(sessions)))[-last:]:
        v = nse_nifty_close(d)          # NSE's official close also replaces Yahoo's figure when the two differ
        if np.isfinite(v):
            rows.append({"Date": d, "Close": v})
    if not rows:
        return df
    return (pd.concat([df.assign(Date=pd.to_datetime(df["Date"])), pd.DataFrame(rows)], ignore_index=True)
            .drop_duplicates("Date", keep="last").sort_values("Date").reset_index(drop=True))


def market_open(now=None) -> bool:
    """NSE cash session on a weekday, in IST (a few minutes extra for Yahoo's delay)."""
    now = now or datetime.now(timezone(timedelta(hours=5, minutes=30)))
    if pd.Timestamp(now.date()) in H.load_holidays():
        return False
    return now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) < (15, 45)


def live_closes(symbols) -> pd.DataFrame:
    """Latest price of each index: the last few daily bars, with today's newest 5-minute price on top.
    Columns = Yahoo symbols. Empty frame if Yahoo is unreachable."""
    daily = fetch_index_closes(symbols, "5d")
    try:
        import yfinance as yf
        df = yf.download(list(symbols), period="1d", interval="5m", auto_adjust=True, progress=False,
                         threads=True, timeout=8)
        close = df["Close"].dropna(how="all")
        if not close.empty:
            last = close.ffill().iloc[[-1]]
            last.index = pd.to_datetime(last.index).tz_localize(None).normalize()
            if daily.empty:
                daily = last
            elif market_open():
                daily = last.combine_first(daily)
            else:               # after the close the daily bar holds the official close: 5-minute price only fills gaps
                daily = daily.combine_first(last)
    except Exception:
        pass
    return daily


def overlay(history: pd.DataFrame, live: pd.DataFrame) -> pd.DataFrame:
    """History with newer / fresher values from `live` laid on top."""
    if live is None or live.empty:
        return history if history is not None else pd.DataFrame()
    if history is None or history.empty:
        return live.sort_index()
    return live.combine_first(history).sort_index()


def snapshot(df: pd.DataFrame, vix: pd.DataFrame | None = None, asof=None) -> dict:
    """Trend summary of an index. {} when data is missing.
    asof: ignore bars after this date (keeps Nifty aligned with EOD bhavcopy data)."""
    if df is not None and not df.empty and asof is not None:
        df = df[pd.to_datetime(df["Date"]) <= pd.Timestamp(asof)]
    if df is None or df.empty or len(df) < 25:
        return {}
    c = df["Close"].astype(float).values
    n = len(c)
    out = {"price": round(float(c[-1]), 2), "asof": df["Date"].iloc[-1],
           "chg_1d": round((c[-1] / c[-2] - 1) * 100, 2)}
    for k, name in ((5, "ret_1w"), (M1, "ret_1m"), (M3, "ret_3m")):
        out[name] = round((c[-1] / c[-1 - k] - 1) * 100, 2) if n > k else None
    for w in (20, 50, 200):
        out[f"dma{w}"] = round(float(c[-w:].mean()), 2) if n >= w else None
    p = c[-1]
    a50 = out["dma50"] is not None and p > out["dma50"]
    if out["dma200"] is not None:
        a200 = p > out["dma200"]
        out["dist_200"] = round((p / out["dma200"] - 1) * 100, 2)
        if a200 and a50:
            out["trend"] = "🟢 Bullish (above 50 & 200 DMA)"
        elif a200:
            out["trend"] = "🟡 Cautious (above 200, below 50)"
        elif a50:
            out["trend"] = "🟡 Recovering (above 50, below 200)"
        else:
            out["trend"] = "🔴 Bearish (below 50 & 200 DMA)"
    else:
        out["dist_200"] = None
        out["trend"] = "🟢 Above 50 DMA" if a50 else "🔴 Below 50 DMA"
    hi = float(c[-252:].max())
    out["from_52w_high"] = round((p / hi - 1) * 100, 2)
    if vix is not None and not vix.empty:
        out["vix"] = round(float(vix["Close"].iloc[-1]), 2)
    return out


def return_between(df: pd.DataFrame, d0, d1) -> float:
    """Index % return between two dates (ffill on holidays). NaN if unavailable."""
    if df is None or df.empty:
        return float("nan")
    s = df.set_index("Date")["Close"].astype(float)
    try:
        a = s.reindex([pd.Timestamp(d0)], method="ffill").iloc[0]
        b = s.reindex([pd.Timestamp(d1)], method="ffill").iloc[0]
        return float((b / a - 1) * 100) if pd.notna(a) and pd.notna(b) and a > 0 else float("nan")
    except Exception:
        return float("nan")


# ----------------------------------------------------------------------------- many indices side by side
# (name, Yahoo symbol, group, the NSE-style sector it stands for, or "")
INDEXES = [
    ("Nifty 50", "^NSEI", "Broad", ""), ("Sensex", "^BSESN", "Broad", ""),
    ("Nifty Next 50", "^NSMIDCP", "Broad", ""), ("Nifty Midcap 100", "NIFTY_MIDCAP_100.NS", "Broad", ""),
    ("Nifty Smallcap 100", "^CNXSC", "Broad", ""),
    ("Bank Nifty", "^NSEBANK", "Sector", "Financial Services"), ("Nifty Fin Service", "NIFTY_FIN_SERVICE.NS", "Sector", "Financial Services"),
    ("Nifty PSU Bank", "^CNXPSUBANK", "Sector", "Financial Services"),
    ("Nifty IT", "^CNXIT", "Sector", "Information Technology"), ("Nifty Auto", "^CNXAUTO", "Sector", "Automobile and Auto Components"),
    ("Nifty Pharma", "^CNXPHARMA", "Sector", "Healthcare"), ("Nifty FMCG", "^CNXFMCG", "Sector", "Fast Moving Consumer Goods"),
    ("Nifty Metal", "^CNXMETAL", "Sector", "Metals & Mining"), ("Nifty Realty", "^CNXREALTY", "Sector", "Realty"),
    ("Nifty Energy", "^CNXENERGY", "Sector", "Oil, Gas & Consumable Fuels"), ("Nifty Media", "^CNXMEDIA", "Sector", "Media, Entertainment & Publication"),
    ("Nifty Infra", "^CNXINFRA", "Sector", "Construction"), ("Nifty PSE", "^CNXPSE", "Theme", ""),
    ("Nifty Consumption", "^CNXCONSUM", "Theme", ""),
]


# TradingView chart symbols for the Chart link (the link opens the chart for this symbol)
TV_SYMBOLS = {
    "Nifty 50": "NSE:NIFTY", "Sensex": "BSE:SENSEX", "Nifty Next 50": "NSE:NIFTYJR", "Nifty Midcap 100": "NSE:CNXMIDCAP",
    "Nifty Smallcap 100": "NSE:CNXSMALLCAP", "Bank Nifty": "NSE:BANKNIFTY", "Nifty Fin Service": "NSE:CNXFINANCE",
    "Nifty PSU Bank": "NSE:CNXPSUBANK", "Nifty IT": "NSE:CNXIT", "Nifty Auto": "NSE:CNXAUTO", "Nifty Pharma": "NSE:CNXPHARMA",
    "Nifty FMCG": "NSE:CNXFMCG", "Nifty Metal": "NSE:CNXMETAL", "Nifty Realty": "NSE:CNXREALTY", "Nifty Energy": "NSE:CNXENERGY",
    "Nifty Media": "NSE:CNXMEDIA", "Nifty Infra": "NSE:CNXINFRA", "Nifty PSE": "NSE:CNXPSE", "Nifty Consumption": "NSE:CNXCONSUM",
}


def tv_url(name: str) -> str:
    from urllib.parse import quote
    return f"https://www.tradingview.com/chart/?symbol={quote(TV_SYMBOLS.get(name, name), safe='')}"


def dma_state(c, fresh: int = 60) -> str:
    """50 DMA against 200 DMA. A cross in the last `fresh` sessions is named with its age; otherwise just the side."""
    c = np.asarray(c, dtype=float)
    if len(c) < 200:
        return ""
    s = pd.Series(c)
    d = (s.rolling(50).mean() - s.rolling(200).mean()).dropna()
    if d.empty:
        return ""
    sign = np.sign(d.values)
    chg = np.where(sign[1:] != sign[:-1])[0]
    up = d.iloc[-1] > 0
    if len(chg):
        ago = len(d) - 1 - (chg[-1] + 1)
        if ago <= fresh:
            when = "today" if ago == 0 else f"{ago} sessions ago"
            return f"Golden cross {when} (bullish)" if up else f"Death cross {when} (bearish)"
    return "Bullish: 50 DMA above 200 DMA" if up else "Bearish: 50 DMA below 200 DMA"


def live_quotes(symbols=(("Nifty 50", "^NSEI"), ("Sensex", "^BSESN"), ("Bank Nifty", "^NSEBANK"))) -> list:
    """[(name, last, change %)] from Yahoo's quote feed. Not an exchange feed: can be late. Raises if nothing came back."""
    import yfinance as yf
    out = []
    for name, sym in symbols:
        try:
            fi = yf.Ticker(sym).fast_info
            last, prev = float(fi["last_price"]), float(fi["previous_close"])
            if np.isfinite(last) and np.isfinite(prev) and prev:
                out.append((name, last, (last / prev - 1) * 100))
        except Exception:
            continue
    if not out:
        raise RuntimeError("no live quote")
    return out


def fetch_index_closes(symbols, period: str = "2y") -> pd.DataFrame:
    """Daily closes of several indices in one download: columns = Yahoo symbols. Missing ones are simply absent."""
    try:
        import yfinance as yf
        df = yf.download(list(symbols), period=period, interval="1d", auto_adjust=True, progress=False,
                         threads=True, timeout=8)
        if df is None or df.empty:
            return pd.DataFrame()
        close = df["Close"] if isinstance(df.columns, pd.MultiIndex) else df[["Close"]].rename(columns={"Close": list(symbols)[0]})
        close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
        return close.dropna(how="all")
    except Exception:
        return pd.DataFrame()


def index_table(closes: pd.DataFrame, asof=None) -> pd.DataFrame:
    """Return table per index: Last, 1D / 1W / 1M / 3M %, vs 50 DMA %, 1M relative to Nifty 50. Indices with too little
    data are left out. `asof` cuts bars after the bhavcopy date so every row refers to the same session."""
    cols = ["Index", "Group", "Sector", "Last", "Ret_1D", "Ret_1W", "Ret_1M", "Ret_3M", "vs_50DMA", "vs_200DMA", "DMA_Cross", "RS_1M", "Trend", "Chart"]
    if closes is None or closes.empty:
        return pd.DataFrame(columns=cols)
    if asof is not None:
        closes = closes[closes.index <= pd.Timestamp(asof)]
    rows = []
    for name, sym, grp, sec in INDEXES:
        if sym not in closes.columns:
            continue
        c = closes[sym].dropna().astype(float).values
        n = len(c)
        if n < 25:
            continue
        r = lambda k: (c[-1] / c[-1 - k] - 1) * 100 if n > k else np.nan
        d50 = float(c[-50:].mean()) if n >= 50 else np.nan
        d200 = float(c[-200:].mean()) if n >= 200 else np.nan
        rows.append({"Index": name, "Group": grp, "Sector": sec, "Last": round(float(c[-1]), 2), "Ret_1D": round(r(1), 2),
                     "Ret_1W": round(r(5), 2), "Ret_1M": round(r(M1), 2), "Ret_3M": round(r(M3), 2),
                     "vs_50DMA": round((c[-1] / d50 - 1) * 100, 2) if np.isfinite(d50) else np.nan,
                     "vs_200DMA": round((c[-1] / d200 - 1) * 100, 2) if np.isfinite(d200) else np.nan,
                     "DMA_Cross": dma_state(c), "Chart": tv_url(name)})
    out = pd.DataFrame(rows, columns=[c for c in cols if c not in ("RS_1M", "Trend")])
    if out.empty:
        return pd.DataFrame(columns=cols)
    base = out.loc[out.Index == "Nifty 50", "Ret_1M"]
    out["RS_1M"] = (out.Ret_1M - float(base.iloc[0])).round(2) if len(base) else np.nan
    out["Trend"] = np.where(out.vs_50DMA > 0, "Above 50 DMA", np.where(out.vs_50DMA <= 0, "Below 50 DMA", ""))
    return out[cols]
