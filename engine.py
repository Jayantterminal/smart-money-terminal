"""
engine.py - Smart Money Terminal data engine (v12 signal logic)
Fixes over v10:
  - Split/bonus adjustment direction was INVERTED (prices x2 instead of /2) -> fixed
  - Split detection no longer depends on delivery-qty (more robust)
  - Re-entry logic: only accumulation signals are logged, same-day not counted,
    consecutive days = one episode (not a "repeat"), SL-hit tracked properly
  - Market breadth: liquid universe only, consistent denominators, split-adjusted
  - Fund/ETF filter no longer drops real stocks (GOLDIAM, SILVERTUC ...)
  - Fetch window trimmed, error counter no longer counts holidays/today
  - Sector rotation ignores "Unknown" bucket
"""
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from datetime import time as dtime
from io import StringIO

import numpy as np
import pandas as pd
import requests

import nse_holidays as _holidays

IST = timezone(timedelta(hours=5, minutes=30))
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(_BASE_DIR, ".nse_cache")
DATA_DIR = os.path.join(_BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "signals_log.db")
SIGNALS_CSV = os.path.join(DATA_DIR, "signals_log.csv")
try:
    os.makedirs(CACHE_DIR, exist_ok=True)
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception:
    pass

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120 Safari/537.36"),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

FRESH_SET = {"Spike today", "Spike (last 3D)", "Building (5D)"}
ACC_SIGNALS = {"Accumulation", "Strong Accumulation"}

SECTOR_OF = {
    "RELIANCE": "Oil Gas & Consumable Fuels", "TCS": "Information Technology",
    "HDFCBANK": "Financial Services", "INFY": "Information Technology",
    "ICICIBANK": "Financial Services", "HINDUNILVR": "FMCG",
    "SBIN": "Financial Services", "BHARTIARTL": "Telecommunication",
    "ITC": "FMCG", "KOTAKBANK": "Financial Services", "LT": "Construction",
    "AXISBANK": "Financial Services", "BAJFINANCE": "Financial Services",
    "BAJAJHFL": "Financial Services", "ASIANPAINT": "Consumer Durables",
    "MARUTI": "Automobile", "BAJAJFINSV": "Financial Services",
    "TITAN": "Consumer Durables", "SUNPHARMA": "Pharmaceuticals",
    "ULTRACEMCO": "Cement", "WIPRO": "Information Technology",
    "NESTLEIND": "FMCG", "TATAMOTORS": "Automobile", "NTPC": "Power",
    "POWERGRID": "Power", "M&M": "Automobile", "TATASTEEL": "Metals",
    "JSWSTEEL": "Metals", "ADANIENT": "Diversified", "ADANIPORTS": "Services",
    "COALINDIA": "Mining", "HCLTECH": "Information Technology",
    "TECHM": "Information Technology", "INDUSINDBK": "Financial Services",
    "GRASIM": "Cement", "HINDALCO": "Metals", "DRREDDY": "Pharmaceuticals",
    "CIPLA": "Pharmaceuticals", "DIVISLAB": "Pharmaceuticals",
    "BRITANNIA": "FMCG", "EICHERMOT": "Automobile", "HEROMOTOCO": "Automobile",
    "APOLLOHOSP": "Healthcare", "SBILIFE": "Financial Services",
    "HDFCLIFE": "Financial Services", "BPCL": "Oil Gas & Consumable Fuels",
    "IOC": "Oil Gas & Consumable Fuels", "ONGC": "Oil Gas & Consumable Fuels",
    "SHREECEM": "Cement", "PIDILITIND": "Chemicals", "DMART": "Retail",
    "GODREJCP": "FMCG", "HAVELLS": "Consumer Durables", "DABUR": "FMCG",
    "MARICO": "FMCG", "COLPAL": "FMCG", "BERGEPAINT": "Consumer Durables",
    "SIEMENS": "Capital Goods", "BOSCHLTD": "Automobile",
    "LTIM": "Information Technology",
}


def now_ist():
    return datetime.now(IST)


def _bhav_url(dt):
    return f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{dt:%d%m%Y}.csv"


_MIN_ROWS = 500          # a real full bhavcopy has ~2,000+ rows; anything tiny is a partial/garbage file


def _http_get_text(url, tries=3, timeout=25):
    """(status, text). Retries timeouts / 5xx / 403 / 429 with backoff; 404 returns at once (holiday)."""
    last = (None, "")
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return 200, r.text
            if r.status_code == 404:
                return 404, ""
            last = (r.status_code, "")
        except Exception:
            last = (None, "")
        time.sleep(1.5 * (i + 1))
    return last


def _bhav_ok(df):
    cols = {str(c).strip() for c in df.columns}
    return len(df) >= _MIN_ROWS and {"SYMBOL", "SERIES", "CLOSE_PRICE"}.issubset(cols)


def _fetch_bhav_day(dt):
    fp = os.path.join(CACHE_DIR, f"sec_bhav_{dt:%Y%m%d}.csv")
    none_fp = fp[:-4] + ".none"                       # negative cache: confirmed holiday / no file
    if os.path.exists(fp):
        try:
            df = pd.read_csv(fp)
            df.columns = [str(c).strip() for c in df.columns]
            if _bhav_ok(df):
                return df
        except Exception:
            pass
        try:
            os.remove(fp)                             # corrupt / partial cache -> refetch
        except Exception:
            pass
    if os.path.exists(none_fp):
        return None
    status, text = _http_get_text(_bhav_url(dt))
    if status == 404:
        if dt < now_ist().date() - timedelta(days=2):  # only trust 404 for older days
            try:
                open(none_fp, "w").close()
            except Exception:
                pass
        return None
    if status != 200 or len(text) < 200:
        return None
    try:
        df = pd.read_csv(StringIO(text))
    except Exception:
        return None
    df.columns = [str(c).strip() for c in df.columns]
    if not _bhav_ok(df):
        return None
    today = now_ist()
    if dt < today.date() or today.time() >= dtime(19, 0):   # don't freeze a possibly-partial same-day file
        try:
            df.to_csv(fp, index=False)
        except Exception:
            pass
    return df


_FUND_RE = (r"(?:NIFTY|BEES$|ETF$|IETF$|^LIQUID|^GSEC|^SDL|^E-GOLD|"
            r"^(?:GOLD|SILVER)(?:BEES|ETF|IETF|CASE|ADD|SHARE|\d|$))")


def _prune_cache(keep_days=420):
    try:
        cutoff = now_ist().date() - timedelta(days=keep_days)
        for fn in os.listdir(CACHE_DIR):
            m = re.match(r"sec_bhav_(\d{8})\.(?:csv|none)$", fn)
            if m and datetime.strptime(m.group(1), "%Y%m%d").date() < cutoff:
                os.remove(os.path.join(CACHE_DIR, fn))
    except Exception:
        pass


def fetch_history(days=65):
    today = now_ist().date()
    dates_to_fetch = []
    for i in range(int(days * 1.6) + 10):          # calendar days (~81 weekdays for 65 sessions)
        d = today - timedelta(days=i)
        if d.weekday() >= 5:
            continue
        dates_to_fetch.append(d)

    errs = 0
    results = []

    def _safe(d):
        try:
            return (d, _fetch_bhav_day(d))
        except Exception:
            return (d, None)

    with ThreadPoolExecutor(max_workers=10) as ex:
        futures = [ex.submit(_safe, d) for d in dates_to_fetch]
        for f in as_completed(futures):
            try:
                results.append(f.result())
            except Exception:
                errs += 1

    results.sort(key=lambda x: x[0], reverse=True)
    frames = []
    dropped = 0
    invalid = 0
    missing = 0          # holidays / not-yet-published days (informational only)
    seen_ok = False
    for d, df in results:
        if len(frames) >= days:
            break
        if df is None or df.empty:
            if seen_ok:
                missing += 1       # today's file not out yet is NOT counted
            continue
        df.columns = [str(c).strip() for c in df.columns]
        date_col = None
        for c in ("DATE1", "DATE", "TIMESTAMP"):
            if c in df.columns:
                date_col = c
                break
        need = {"SYMBOL", "SERIES", "PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE",
                "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY", "DELIV_QTY", "DELIV_PER"}
        if not need.issubset(df.columns) or date_col is None:
            errs += 1
            continue
        opt_cols = [c for c in ["TURNOVER_LACS", "NO_OF_TRADES", "AVG_PRICE", "LAST_PRICE"]
                    if c in df.columns]
        df = df[df["SERIES"].astype(str).str.strip().isin(["EQ", "BE"])].copy()
        df["Symbol"] = df["SYMBOL"].astype(str).str.strip()
        df["SERIES"] = df["SERIES"].astype(str).str.strip()
        df["Date"] = pd.to_datetime(df[date_col].astype(str).str.strip(), errors="coerce")
        for c in ["PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE",
                  "TTL_TRD_QNTY", "DELIV_QTY", "DELIV_PER"] + opt_cols:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        before = len(df)
        df = df.dropna(subset=["Date", "CLOSE_PRICE", "Symbol"])
        dropped += max(0, before - len(df))
        bad = ((df.HIGH_PRICE < df.LOW_PRICE) | (df.CLOSE_PRICE <= 0)
               | (df.CLOSE_PRICE > df.HIGH_PRICE * 1.005) | (df.CLOSE_PRICE < df.LOW_PRICE * 0.995)
               | (df.TTL_TRD_QNTY < 0) | (df.DELIV_QTY < 0)
               | (df.DELIV_QTY > df.TTL_TRD_QNTY * 1.001) | (df.DELIV_PER > 100.5))
        invalid += int(bad.sum())
        df = df[~bad]
        if df.empty:
            errs += 1
            continue
        seen_ok = True
        base_cols = ["Date", "Symbol", "SERIES", "PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE",
                     "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY", "DELIV_QTY", "DELIV_PER"]
        frames.append(df[base_cols + opt_cols])

    if not frames:
        return pd.DataFrame(), {"days": 0, "errors": errs, "missing": missing,
                                "delivery_cov": 0.0, "dropped": dropped, "invalid": invalid}

    hist = pd.concat(frames, ignore_index=True)
    hist = (hist.drop_duplicates(subset=["Date", "Symbol"])
                .sort_values(["Date", "Symbol"]).reset_index(drop=True))
    hist = hist[~hist.Symbol.str.contains(_FUND_RE, case=False, regex=True, na=False)]
    mask = hist.DELIV_PER.isna() & hist.TTL_TRD_QNTY.gt(0)
    hist.loc[mask, "DELIV_PER"] = (hist.loc[mask, "DELIV_QTY"]
                                    / hist.loc[mask, "TTL_TRD_QNTY"] * 100).round(2)
    for c in ["TURNOVER_LACS", "NO_OF_TRADES", "AVG_PRICE", "LAST_PRICE"]:
        if c not in hist.columns:
            hist[c] = np.nan
    delivery_cov = float(hist.DELIV_PER.notna().mean() * 100) if len(hist) else 0.0
    info = {"days": int(hist.Date.nunique()), "errors": int(errs), "missing": int(missing),
            "delivery_cov": round(delivery_cov, 1), "dropped": int(dropped), "invalid": int(invalid)}
    _prune_cache()
    return hist, info


UNIVERSE_CSV = os.path.join(DATA_DIR, "universe.csv")        # Symbol, Company, Industry (cache of NSE index lists)
_UNIVERSE_URLS = [
    "ind_nifty500list.csv",
    "ind_niftytotalmarketlist.csv",
    "ind_niftymicrocap250_list.csv",
    "ind_niftysmallcap250list.csv",
]
_UNIVERSE_HOSTS = ["https://nsearchives.nseindia.com/content/indices/", "https://archives.nseindia.com/content/indices/"]
_UNI_MEMO = {}


def load_universe():
    """Cached symbol -> company / industry table (written by fetch_universe_info). Empty frame if none."""
    try:
        if os.path.exists(UNIVERSE_CSV):
            df = pd.read_csv(UNIVERSE_CSV)
            if {"Symbol", "Company", "Industry"}.issubset(df.columns):
                return df
    except Exception:
        pass
    return pd.DataFrame(columns=["Symbol", "Company", "Industry"])


def _parse_universe_csv(text):
    df = pd.read_csv(StringIO(text))
    df.columns = [str(c).strip() for c in df.columns]
    low = {c.lower(): c for c in df.columns}
    sym_c = low.get("symbol")
    ind_c = low.get("industry") or low.get("sector") or low.get("basic industry")
    name_c = low.get("company name") or low.get("company")
    if not sym_c:
        return pd.DataFrame(columns=["Symbol", "Company", "Industry"])
    out = pd.DataFrame({
        "Symbol": df[sym_c].astype(str).str.strip().str.upper(),
        "Company": df[name_c].astype(str).str.strip() if name_c else "",
        "Industry": df[ind_c].astype(str).str.strip() if ind_c else "",
    })
    return out[out.Symbol.str.len() > 0]


def fetch_universe_info(force=False):
    """Symbol / Company / Industry from several NSE index constituent lists (Nifty 500 + Total Market + Microcap/Smallcap
    250), merged, so far fewer stocks are left as 'Unknown'. Each list that fails is skipped. The merged result is
    cached to data/universe.csv; if every download fails, that cache is used (so a blocked server never turns
    every sector into 'Unknown')."""
    if not force and "df" in _UNI_MEMO:
        return _UNI_MEMO["df"]
    frames = []
    for fn in _UNIVERSE_URLS:
        for host in _UNIVERSE_HOSTS:
            try:
                r = requests.get(host + fn, headers=HEADERS, timeout=15)
                if r.status_code != 200 or len(r.text) < 100:
                    continue
                part = _parse_universe_csv(r.text)
                if not part.empty:
                    frames.append(part)
                    break
            except Exception:
                continue
    cached = load_universe()
    if frames:
        new = pd.concat(frames, ignore_index=True)
        new = new[new.Industry.astype(str).str.len() > 0].drop_duplicates("Symbol", keep="first")
        # fresh data wins; symbols that dropped out of every list keep their cached row
        merged = pd.concat([new, cached[~cached.Symbol.isin(new.Symbol)]], ignore_index=True)
        if len(new) >= 200:
            try:
                os.makedirs(DATA_DIR, exist_ok=True)
                merged.to_csv(UNIVERSE_CSV, index=False)
            except Exception:
                pass
        df = merged
    else:
        df = cached
    _UNI_MEMO["df"] = df
    return df


def fetch_sector_map():
    """symbol -> industry. Built-in list for the biggest names is only the last fallback."""
    out = dict(SECTOR_OF)
    try:                                   # coarse TradingView sectors only fill stocks the NSE lists do not cover
        ex = pd.read_csv(os.path.join(DATA_DIR, "sector_extra.csv"))
        out.update(dict(zip(ex.Symbol.astype(str), ex.Sector.astype(str))))
    except Exception:
        pass
    try:
        df = fetch_universe_info()
        if not df.empty:
            out.update(dict(zip(df.Symbol, df.Industry)))       # NSE's own industry always wins
    except Exception:
        pass
    return out


def fetch_company_map():
    """symbol -> company name (empty dict if no list could be loaded)."""
    try:
        df = fetch_universe_info()
        if not df.empty:
            return {s: n for s, n in zip(df.Symbol, df.Company) if isinstance(n, str) and n and n != "nan"}
    except Exception:
        pass
    return {}


def add_company(scr, company_map=None):
    """Adds a 'Company' column (falls back to the symbol). Safe on an empty frame."""
    if scr is None or scr.empty:
        return scr
    attrs = dict(getattr(scr, "attrs", {}))
    cm = fetch_company_map() if company_map is None else company_map
    out = scr.copy()
    out["Company"] = out.Symbol.map(lambda s_: cm.get(str(s_).upper(), "")).replace("", np.nan).fillna(out.Symbol)
    out.attrs = attrs
    return out


SPLIT_RATIOS = (0.05, 0.1, 0.125, 1 / 6, 0.2, 0.25, 1 / 3, 0.4, 0.5, 0.6, 2 / 3)
SPLIT_GAP = 0.70          # an open 30%+ below the last close is a corporate action (ordinary circuit limit is 20%)


CORP_ACTIONS_FILE = "corp_actions.csv"        # Symbol, Ex_Date, Factor (price factor: bonus 1:3 -> 0.75)
_corp_cache = {}


def _corp_actions():
    """{symbol: [(ex_date, price factor), ...]} from data/corp_actions.csv (re-read only when the file changes)."""
    p = os.path.join(DATA_DIR, CORP_ACTIONS_FILE)
    try:
        key = (p, os.path.getmtime(p))
    except OSError:
        return {}
    if key not in _corp_cache:
        out = {}
        try:
            d = pd.read_csv(p)
            for s, day, f in zip(d.Symbol.astype(str), pd.to_datetime(d.Ex_Date), d.Factor.astype(float)):
                out.setdefault(s, []).append((day, f))
        except Exception as ex:
            print("Corporate actions file unreadable:", ex)
        _corp_cache.clear()
        _corp_cache[key] = out
    return _corp_cache[key]


def refresh_corp_actions(symbols, chunk=200):
    """Daily job: split / bonus dates of the last year from Yahoo, merged into data/corp_actions.csv.
    Returns (events on file, batches that failed). Old rows are kept when Yahoo does not answer."""
    import yfinance as yf
    syms = sorted({str(s) for s in symbols})
    rows, failed = [], 0
    for i in range(0, len(syms), chunk):
        part = [s + ".NS" for s in syms[i:i + chunk]]
        try:
            df = yf.download(part, period="1y", interval="1d", actions=True, auto_adjust=False, progress=False,
                             threads=True, timeout=15)
            sp = df["Stock Splits"]
            if isinstance(sp, pd.Series):
                sp = sp.to_frame(part[0])
            for col in sp.columns:
                hit = sp[col][sp[col].fillna(0) > 0]
                for day, ratio in hit.items():
                    if ratio != 1:
                        rows.append((str(col)[:-3], f"{pd.Timestamp(day):%Y-%m-%d}", round(1.0 / float(ratio), 6)))
        except Exception:
            failed += 1
    p = os.path.join(DATA_DIR, CORP_ACTIONS_FILE)
    new = pd.DataFrame(rows, columns=["Symbol", "Ex_Date", "Factor"])
    if os.path.exists(p):
        new = pd.concat([pd.read_csv(p), new], ignore_index=True)
    new = new.drop_duplicates(["Symbol", "Ex_Date"], keep="last").sort_values(["Symbol", "Ex_Date"])
    if not new.empty:
        os.makedirs(DATA_DIR, exist_ok=True)
        new.to_csv(p, index=False)
    return len(new), failed


def _split_ratio(g):
    """Price factor of a split / bonus / demerger on each row (1.0 = none).
    Two ways to see one: NSE's PREV_CLOSE differs a lot from the actual previous close, or (the usual case in the
    daily bhavcopy, where PREV_CLOSE is NOT adjusted) the whole day trades 30%+ below the previous close."""
    prev_close = g["PREV_CLOSE"].astype(float).values
    close = g["CLOSE_PRICE"].astype(float).values
    opn = g["OPEN_PRICE"].astype(float).values if "OPEN_PRICE" in g.columns else None
    high = g["HIGH_PRICE"].astype(float).values if "HIGH_PRICE" in g.columns else None
    r = np.ones(len(g))
    for i in range(1, len(g)):
        if not (close[i - 1] > 0 and prev_close[i] > 0):
            continue
        x = prev_close[i] / close[i - 1]
        if (1.5 <= x <= 25.0) or (0.04 <= x <= 0.85):
            r[i] = x
        elif opn is not None and high is not None and abs(x - 1) <= 0.02 and opn[i] > 0:
            gap = opn[i] / close[i - 1]
            if 0.04 <= gap <= SPLIT_GAP and high[i] / close[i - 1] <= 0.75:
                near = min(SPLIT_RATIOS, key=lambda c: abs(gap / c - 1))
                r[i] = near if abs(gap / near - 1) <= 0.08 else gap
    # listed split / bonus dates: catch the small ones (bonus 1:3, 1:4) that the price gap alone cannot prove
    if opn is not None and "Symbol" in g.columns and "Date" in g.columns and len(g) > 1:
        events = _corp_actions().get(str(g["Symbol"].iloc[0]))
        if events:
            days = pd.to_datetime(g["Date"]).values
            for day, f in events:
                i = int(np.searchsorted(days, np.datetime64(day)))
                if not (0 < i < len(g)) or r[i] != 1.0 or (pd.Timestamp(days[i]) - day).days > 5:
                    continue
                if close[i - 1] > 0 and opn[i] > 0 and 0.01 <= f <= 100:
                    gap = opn[i] / close[i - 1]
                    # the price must really have moved that way (wrong or already-adjusted data is ignored)
                    if abs(gap / f - 1) <= 0.12 and abs(gap / f - 1) < abs(gap - 1):
                        r[i] = f
    return r


def _detect_split_events(g):
    if g is None or len(g) < 2:
        return []
    g = g.sort_values("Date").reset_index(drop=True)
    r = _split_ratio(g)
    return [i for i in range(1, len(g)) if r[i] != 1.0]


def _adjust_splits(g):
    """Back-adjust prices (x ratio) and quantities (/ ratio) before each split date.
    Split 1:2 -> ratio 0.5 -> old prices halved, old quantities doubled."""
    if g is None or len(g) < 2:
        return g, False
    g = g.sort_values("Date").reset_index(drop=True).copy()
    r = _split_ratio(g)
    if not (r != 1.0).any():
        return g, False
    cum = np.ones(len(g))
    for i in range(1, len(g)):
        if r[i] != 1.0:
            cum[:i] = cum[:i] * r[i]
    for col in ["OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "PREV_CLOSE"]:
        g[col] = g[col].astype(float) * cum
    for col in ["DELIV_QTY", "TTL_TRD_QNTY"]:
        g[col] = g[col].astype(float) / cum
    # where NSE left PREV_CLOSE unadjusted, the ex-date must compare with the adjusted previous close
    close, prev = g["CLOSE_PRICE"].values, g["PREV_CLOSE"].values.copy()
    for i in range(1, len(g)):
        if r[i] != 1.0 and close[i - 1] > 0 and abs(prev[i] * r[i] / close[i - 1] - 1) <= 0.02:
            prev[i] = close[i - 1]
    g["PREV_CLOSE"] = prev
    return g, True


# ============ SIGNAL CONFIG (v12) ============ #
# Every threshold that decides "is this a signal" lives here, in one place.
# NOTE: these are reasoned defaults, NOT backtest-calibrated (no price history for that is bundled).
SCORE_VERSION = "v12"
ACC_MIN_SCORE = 65            # Accumulation needs >= this (old: 50, with ~30 free points)
STRONG_MIN_SCORE = 80
BEAR_EXTRA = 10               # in a bearish market the bar goes up by this much, Strong is switched off
MAX_SIGNAL_PCT = 0.025        # at most ~2.5% of the universe can be flagged ...
MAX_SIGNALS_MIN, MAX_SIGNALS_MAX = 10, 25   # ... and never fewer than 10 / more than 25 slots
SIG_MIN_TURNOVER_CR = 10.0    # avg daily turnover floor for a *signal* (table floor stays at the job's 5 Cr)
SIG_MIN_DELIV_VAL_CR = 2.0    # avg daily delivered value floor
SIG_MIN_PRICE = 20.0          # penny / operator zone
SIG_MIN_TRADES = 1000         # avg trades per day (only enforced when the column exists)
MIN_BASE_SESSIONS = 20        # baseline needs at least this many valid sessions
MIN_COV_1M = 0.80             # share of last-21 sessions that must have delivery data
MIN_COV_BASE = 0.70
WIN_CAP = 3.0                 # per-day delivery capped at 3x baseline median (block deal / rebalance spikes)
MOVE_THR = 0.5                # % close-to-close move needed to call a day "up" or "down"
LOWVOL_FRAC = 0.30            # day volume < 30% of the stock's median volume = noisy delivery %
LAST_DAY_MIN_COV = 0.60       # if fewer than 60% of EQ rows have delivery on the last day -> no signals at all
PLAN_MIN_RISK_PCT = 2.5       # stop never tighter than this
PLAN_MAX_RISK_PCT = 12.0      # wider than this -> no plan (position would be tiny / stop too far)
PLAN_MIN_RR_NET = 1.2         # reward:risk to T1 AFTER costs and stop slippage
PLAN_COST_PCT = 0.30          # round-trip brokerage + STT + charges + entry/exit slippage, % of entry
PLAN_SL_SLIP_PCT = 0.20       # extra adverse fill on a stop-loss (gap / slippage), % of entry
SIGNAL_VALID_SESSIONS = 5     # entry must trigger within this many sessions or the idea expires
TIME_STOP_SESSIONS = 15       # exit if neither SL nor T1 hit by then
EXCLUSIONS_CSV = os.path.join(DATA_DIR, "exclusions.csv")   # optional: Symbol,Reason (ASM/GSM/F&O ban ...)


def _nm(a):
    """NaN-aware mean that returns NaN (not a warning / not 0) when nothing is valid."""
    a = np.asarray(a, dtype=float)
    a = a[np.isfinite(a)]
    return float(a.mean()) if a.size else float("nan")


def _load_exclusions():
    try:
        if os.path.exists(EXCLUSIONS_CSV):
            d = pd.read_csv(EXCLUSIONS_CSV)
            d.columns = [str(c).strip() for c in d.columns]
            if "Symbol" in d.columns:
                rs = d["Reason"] if "Reason" in d.columns else pd.Series("listed", index=d.index)
                return dict(zip(d["Symbol"].astype(str).str.strip().str.upper(), rs.astype(str)))
    except Exception:
        pass
    return {}


def _market_delivery_factor(hist):
    """Per-date market-wide delivery level (1.0 = normal). Index rebalance, quarter-end and F&O expiry
    days lift delivery for EVERYONE; dividing each stock's delivery by this isolates stock-specific change.
    Built on delivered VALUE (qty x close) so splits do not matter."""
    try:
        h = hist
        if "SERIES" in h.columns:
            h = h[h["SERIES"].astype(str) == "EQ"]
        h = h[["Date", "Symbol", "DELIV_QTY", "CLOSE_PRICE"]].copy()
        h["_dv"] = h["DELIV_QTY"] * h["CLOSE_PRICE"]
        piv = h.pivot_table(index="Date", columns="Symbol", values="_dv", aggfunc="last")
        med = piv.median(axis=0, skipna=True)
        ok = med[med > 0]
        if ok.empty:
            return pd.Series(dtype=float)
        cols = ok[ok >= ok.quantile(0.5)].index          # liquid half only -> less noise
        rel = piv[cols].div(med[cols], axis=1)
        f = rel.median(axis=1, skipna=True)
        f = f.where(rel.notna().mean(axis=1) >= 0.5)     # thin / partial day -> neutral factor
        f = f / f.median(skipna=True)
        return f.clip(0.6, 1.8).fillna(1.0)
    except Exception:
        return pd.Series(dtype=float)


def _tier(x, steps):
    """steps = [(threshold, points), ...] high->low; first threshold met wins."""
    for th, pts in steps:
        if x >= th:
            return pts
    return 0



_GATE_LABEL = {
    "history": "short history", "no_delivery": "delivery data missing", "last_day_data": "today's data incomplete",
    "turnover": "low turnover", "deliv_value": "low delivered value", "penny": "price under Rs 20",
    "trades": "few trades", "low_volume_today": "low volume today", "circuit": "circuit-locked",
    "breakdown": "breakdown", "falling_knife": "price falling", "below_50dma": "below 50 DMA",
    "lagging_market": "lagging the market", "no_price_confirmation": "no price confirmation",
    "excluded": "on exclusion list",
}


def _tier_notes(scr, thr, regime, cap_n):
    """One short line per stock saying WHY it has its tier. The score alone can mislead: a 90 can still be plain
    'Accumulation' (a Strong check failed) and a 72 can be 'Neutral' (a hard gate failed)."""
    out = []
    for r in scr.itertuples():
        sig = r.Signal
        try:
            if sig == "Strong Accumulation":
                out.append("Passed every Strong check")
            elif sig == "Accumulation":
                if r.Score >= STRONG_MIN_SCORE:
                    why = []
                    if r.Net_Flow_1M < 30: why.append(f"net flow {r.Net_Flow_1M:.0f}% (needs 30%+)")
                    if r.Buy_Weeks < 3: why.append(f"{int(r.Buy_Weeks)}/4 buy weeks (needs 3+)")
                    if r.Deliv_Val_X_Adj < 1.5: why.append(f"delivery {r.Deliv_Val_X_Adj:.2f}x (needs 1.5x+)")
                    if r.Stage == "Extended (already ran)": why.append("price already extended")
                    if regime == "Bearish": why.append("bearish market")
                    out.append("Not Strong: " + "; ".join(why) if why else "Not Strong")
                else:
                    out.append(f"Score {int(r.Score)} (Strong needs {STRONG_MIN_SCORE}+)")
            elif sig in ("Neutral", "Low volume (ignore)", "Distribution", "Insufficient data"):
                why = []
                gates = [g.split(":")[0] for g in str(r.Gate_Fail).split(",") if g]
                why += [_GATE_LABEL.get(g, g) for g in gates]
                if r.Score >= thr:
                    if r.Net_Flow_1M < 12 and not gates: why.append(f"net flow {r.Net_Flow_1M:.0f}% (needs 12%+)")
                    if r.Deliv_Val_X_Adj < 1.25 and not gates: why.append(f"delivery {r.Deliv_Val_X_Adj:.2f}x (needs 1.25x+)")
                    if not why: why.append(f"cut by the daily signal cap ({cap_n})")
                    out.append(f"Score {int(r.Score)} but " + "; ".join(why))
                elif sig == "Distribution":
                    out.append(f"Net selling {r.Net_Flow_1M:.0f}%")
                else:
                    out.append("; ".join(why) if why else f"Score {int(r.Score)} (needs {thr}+)")
            else:
                out.append("")
        except Exception:
            out.append("")
    return out


def compute_screener(hist, sector_filter, min_turnover_cr, sector_map):
    if hist is None or hist.empty:
        return pd.DataFrame()
    hist = hist.copy()
    hist["Date"] = pd.to_datetime(hist["Date"], errors="coerce")
    hist = hist.dropna(subset=["Date", "Symbol", "CLOSE_PRICE"])
    if hist.empty:
        return pd.DataFrame()
    if sector_map is None:
        sector_map = {}
    excl = _load_exclusions()

    mf = _market_delivery_factor(hist)
    last_date = hist["Date"].max()
    _ld = hist[(hist["Date"] == last_date)]
    if "SERIES" in _ld.columns:
        _ld = _ld[_ld["SERIES"].astype(str) == "EQ"]
    last_day_cov = float(_ld["DELIV_QTY"].notna().mean()) if len(_ld) else 0.0
    last_day_ok = last_day_cov >= LAST_DAY_MIN_COV

    rows = []
    excluded_non_eq = 0
    _sessions = sorted(hist["Date"].unique())
    stale_before = _sessions[-6] if len(_sessions) >= 6 else _sessions[0]
    for sym, g in hist.groupby("Symbol", sort=False):
        if g["Date"].max() < stale_before:      # no trade for over 5 sessions: its old price must not look current
            continue
        # BE / trade-to-trade stocks have compulsory ~100% delivery -> fake accumulation. A symbol that
        # was BE (or flipped EQ<->BE) anywhere in the window is excluded entirely.
        # A fresh listing (< 20 sessions) is kept so it can be searched; its "history" gate blocks any signal.
        non_eq = "SERIES" in g.columns and (g["SERIES"].astype(str) != "EQ").any()
        late_start = g["Date"].min() > hist["Date"].min()
        if non_eq and not (late_start and len(g) < 20):
            excluded_non_eq += 1
            continue
        g, had_split = _adjust_splits(g)
        is_new_listing = len(g) < 20

        c = g["CLOSE_PRICE"].astype(float).values
        h = g["HIGH_PRICE"].astype(float).values
        l = g["LOW_PRICE"].astype(float).values
        pc = g["PREV_CLOSE"].astype(float).values
        v = g["TTL_TRD_QNTY"].fillna(0).astype(float).values
        dates = pd.to_datetime(g["Date"].values)
        # delivery stays NaN when missing (a missing value is NOT zero delivery) and is market-adjusted
        f_arr = mf.reindex(dates).fillna(1.0).values if len(mf) else np.ones(len(g))
        dq_raw = g["DELIV_QTY"].astype(float).values
        dq = dq_raw / f_arr
        dp = g["DELIV_PER"].astype(float).values

        price = c[-1]
        prev = pc[-1] if pc[-1] > 0 else (c[-2] if len(c) > 1 else price)
        chg_pct = (price / prev - 1) * 100 if prev else 0.0

        n = len(g)
        i1m = max(0, n - 21); i3m = max(0, n - 63)
        with np.errstate(divide="ignore", invalid="ignore"):
            ret_d = np.where(pc > 0, (c / pc - 1) * 100, 0.0)
        vmed = float(np.median(v[v > 0])) if (v > 0).any() else 0.0
        lowvol = v < LOWVOL_FRAC * vmed if vmed > 0 else np.zeros(n, bool)

        # ---- delivery baseline: robust (winsorised) and only over days that really have data ----
        dq_1m = dq[i1m:]; dq_b = dq[i3m:i1m]
        n_base = int(np.isfinite(dq_b).sum())
        cov_1m = float(np.isfinite(dq_1m).mean()) if len(dq_1m) else 0.0
        cov_b = float(np.isfinite(dq_b).mean()) if len(dq_b) else 0.0
        pos_b = dq_b[np.isfinite(dq_b) & (dq_b > 0)]
        base_med = float(np.median(pos_b)) if pos_b.size else 0.0
        cap = WIN_CAP * base_med if base_med > 0 else np.inf
        avg_dq_1m = _nm(np.minimum(dq_1m, cap))
        avg_dq_3m = _nm(np.minimum(dq_b, cap))
        deliv_qty_x = avg_dq_1m / avg_dq_3m if np.isfinite(avg_dq_1m) and np.isfinite(avg_dq_3m) and avg_dq_3m > 0 else 0.0

        dv = dq * c / 1e7                                    # delivered VALUE, Cr (split-safe)
        dv_1m = dv[i1m:]; dv_b = dv[i3m:i1m]
        pos_vb = dv_b[np.isfinite(dv_b) & (dv_b > 0)]
        vcap = WIN_CAP * float(np.median(pos_vb)) if pos_vb.size else np.inf
        dv_avg_1m = _nm(np.minimum(dv_1m, vcap)); dv_avg_b = _nm(np.minimum(dv_b, vcap))
        val_x = dv_avg_1m / dv_avg_b if np.isfinite(dv_avg_1m) and np.isfinite(dv_avg_b) and dv_avg_b > 0 else 0.0

        ok_dp = np.isfinite(dp) & ~lowvol                    # noisy low-volume days do not vote on delivery %
        dp1 = dp[i1m:][ok_dp[i1m:]]; dpb = dp[i3m:i1m][ok_dp[i3m:i1m]]
        deliv_per_1m = float(dp1.mean()) if dp1.size >= 10 else float("nan")
        deliv_per_3m = float(dpb.mean()) if dpb.size >= 15 else float("nan")
        deliv_per_chg = (deliv_per_1m - deliv_per_3m) if np.isfinite(deliv_per_1m) and np.isfinite(deliv_per_3m) else 0.0
        dp_base = deliv_per_3m if np.isfinite(deliv_per_3m) else (float(np.nanmean(dp)) if np.isfinite(dp).any() else 0.0)

        if n >= 2 and np.isfinite(dq_raw[-1]) and np.isfinite(dq_raw[-2]) and dq_raw[-2] > 0:
            dq_dod_pct = (dq_raw[-1] / dq_raw[-2] - 1) * 100
        else:
            dq_dod_pct = 0.0
        dp_dod_pp = float(dp[-1] - dp[-2]) if n >= 2 and np.isfinite(dp[-1]) and np.isfinite(dp[-2]) else 0.0
        _a = _nm(dq[-3:]); _b = _nm(dq[-6:-3]) if n >= 6 else float("nan")
        dq_3d_ratio = float(_a / _b) if np.isfinite(_a) and np.isfinite(_b) and _b > 0 else 1.0

        def _flow(sl):
            up = (ret_d[sl] > MOVE_THR); dn = (ret_d[sl] < -MOVE_THR)
            okd = np.isfinite(dq[sl]) & ~lowvol[sl]
            q = np.where(okd, dq[sl], 0.0)
            tot_ = q[up].sum() + q[dn].sum()                 # directional days only
            return float((q[up].sum() - q[dn].sum()) / tot_ * 100) if tot_ > 0 else 0.0
        net_flow_1m = _flow(slice(i1m, n))
        net_flow_3m = _flow(slice(i3m, i1m)) if i1m > i3m else 0.0

        # ---- buy weeks: only weeks with >=3 sessions count (a half-finished week is not a week) ----
        buy_weeks = 0
        try:
            df_w = pd.DataFrame({"Date": dates, "RET": ret_d, "DQ": np.where(np.isfinite(dq) & ~lowvol, dq, 0.0)})
            df_w["Week"] = df_w["Date"].dt.to_period("W")
            wk_ok = [grp for _, grp in df_w.groupby("Week") if len(grp) >= 3][-4:]
            for grp in wk_ok:
                if grp.DQ[grp.RET > MOVE_THR].sum() > grp.DQ[grp.RET < -MOVE_THR].sum():
                    buy_weeks += 1
        except Exception:
            buy_weeks = 0

        m21 = min(21, n)
        turnover_cr = float((v[-m21:] * c[-m21:]).sum() / 1e7 / m21)
        if "TURNOVER_LACS" in g.columns:           # NSE-reported turnover beats qty x close
            tl = pd.to_numeric(g["TURNOVER_LACS"], errors="coerce").values[-m21:] / 100.0
            if np.isfinite(tl).sum() >= max(1, int(m21 * 0.7)):
                turnover_cr = float(np.nanmean(tl))

        lb_start = max(0, n - 30); lb_end = max(lb_start, n - 2)
        if lb_end - lb_start >= 5:
            rng_lo = float(l[lb_start:lb_end].min()); rng_hi = float(h[lb_start:lb_end].max())
        else:
            rng_lo = float(l[lb_start:].min()); rng_hi = float(h[lb_start:].max())
        rng_pct = ((rng_hi / rng_lo) - 1) * 100 if rng_lo > 0 else 0.0

        low20 = float(l[-min(20, n):].min()); sma20 = float(c[-min(20, n):].mean())
        sma50 = float(c[-50:].mean()) if n >= 50 else float("nan")
        dist_low = (price / low20 - 1) * 100 if low20 > 0 else 0.0
        dist_sma = (price / sma20 - 1) * 100 if sma20 > 0 else 0.0
        if dist_low >= 18 or dist_sma >= 10: stage = "Extended (already ran)"
        elif dist_low >= 10: stage = "Rally on"
        elif dist_low >= 5:  stage = "Early move"
        else:                stage = "Base (not moved)"

        if rng_pct <= 25 and price > rng_hi * 0.99: setup = "Breakout"
        elif rng_pct <= 25 and rng_lo * 0.98 <= price <= rng_hi * 1.02: setup = "In range (base)"
        else: setup = "Trending / wide"
        if price < rng_lo: setup = "Breakdown"

        # ================= TRADE PLAN (v12-B): volatility- and structure-based =================
        with np.errstate(invalid="ignore"):
            tr = np.maximum.reduce([h - l, np.abs(h - np.where(pc > 0, pc, c)), np.abs(l - np.where(pc > 0, pc, c))])
        atr = _nm(tr[-14:])
        if not np.isfinite(atr) or atr <= 0:
            atr = price * 0.025
        atr_pct = atr / price * 100 if price > 0 else 0.0

        if setup == "Breakout":
            entry = rng_hi * 1.005; entry_low = rng_hi * 1.000; entry_high = rng_hi * 1.02
        elif setup == "In range (base)":
            entry_low = rng_lo * 1.01
            entry_high = max(min((rng_lo + rng_hi) / 2, rng_lo * 1.06), entry_low * 1.02)
            entry = entry_high                               # entry always sits INSIDE its own zone
        elif setup == "Trending / wide":
            entry = min(price, sma20); entry_low = entry * 0.98; entry_high = entry * 1.02
        else:
            entry = price; entry_low = price * 0.98; entry_high = price * 1.00

        entry_zone = f"{entry_low:,.2f}–{entry_high:,.2f}"
        if entry_low <= price <= entry_high: entry_status = "In zone"
        elif price > entry_high:             entry_status = "Above zone (wait)"
        else:                                entry_status = "Below zone"
        entry_gap = (price / entry - 1) * 100 if entry > 0 else 0.0

        # stop: the tighter of (structure break, 2 ATR) is NOT used - we take the wider so normal noise
        # does not stop us out, then require the resulting risk to be acceptable (gate below)
        if setup == "Breakout":
            sl_struct = rng_hi - 1.0 * atr
        elif setup == "In range (base)":
            sl_struct = rng_lo - 0.5 * atr
        else:
            sl_struct = low20 - 0.5 * atr
        sl = min(sl_struct, entry - 2.0 * atr, entry * (1 - PLAN_MIN_RISK_PCT / 100))
        if sl <= 0 or sl >= entry:
            sl = entry * 0.92
        risk_abs = entry - sl
        risk_pct = risk_abs / entry * 100 if entry > 0 else 0.0

        # nearest real resistance above entry: local swing highs of the window + range high
        res = float("nan")
        try:
            # significant swing high: highest of +-5 sessions AND price fell >= 2 ATR from it afterwards
            cands = [h[i] for i in range(5, n - 5)
                     if h[i] > entry * 1.01 and h[i] >= h[i - 5:i].max() and h[i] >= h[i + 1:i + 6].max()
                     and h[i] - l[i + 1:i + 11].min() >= 2.0 * atr]
            if rng_hi > entry * 1.01:
                cands.append(rng_hi)
            if cands:
                res = float(min(cands))
        except Exception:
            pass

        # targets are risk multiples (1.5R / 2.5R / 4R); T1 is pulled down to real resistance when that is closer
        t1 = entry + 1.5 * risk_abs
        t2 = entry + 2.5 * risk_abs
        t3 = entry + 4.0 * risk_abs
        res_near = bool(np.isfinite(res) and res < t1)
        if res_near and (res - entry) >= 1.2 * risk_abs:
            t1 = res
        t2 = max(t2, t1 * 1.02)
        t3 = max(t3, t2 * 1.02)

        reward1 = t1 - entry
        rr_t1 = reward1 / risk_abs if risk_abs > 0 else 0.0
        cost = entry * PLAN_COST_PCT / 100
        rr_net = (reward1 - cost) / (risk_abs + cost + entry * PLAN_SL_SLIP_PCT / 100) if risk_abs > 0 else 0.0

        wide_range = rng_pct > 40
        pf = []
        if is_new_listing: pf.append("new_listing")
        if setup == "Breakdown": pf.append("breakdown")
        if wide_range: pf.append("wide_range")
        if risk_pct > PLAN_MAX_RISK_PCT: pf.append("risk_too_wide")
        if res_near and (res - entry) < 1.2 * risk_abs: pf.append("resistance_near")
        if rr_net < PLAN_MIN_RR_NET: pf.append("rr_low")
        plan_valid = len(pf) == 0
        actionable = plan_valid and entry_status == "In zone"

        if pf:
            plan_status = "No trade plan: " + ", ".join(pf)
        elif entry_status == "In zone":
            plan_status = "Price is inside the entry zone."
        elif entry_status == "Above zone (wait)":
            plan_status = "Price is above the zone - wait for a pullback."
        else:
            plan_status = "Price is below the zone - re-check the structure."

        # ---- fresh-trigger logic (reference = robust baseline, price direction required) ----
        dq_ref = avg_dq_3m if np.isfinite(avg_dq_3m) and avg_dq_3m > 0 else (
            avg_dq_1m if np.isfinite(avg_dq_1m) and avg_dq_1m > 0 else 1.0)
        today_dq = float(dq[-1]) if np.isfinite(dq[-1]) else float("nan")
        today_dp = float(dp[-1]) if np.isfinite(dp[-1]) else float("nan")
        today_up = bool(ret_d[-1] > MOVE_THR)
        today_x = today_dq / dq_ref if np.isfinite(today_dq) and dq_ref > 0 else 0.0
        last5_x = _nm(dq[-5:]) / dq_ref if dq_ref > 0 else 0.0
        last5_x = last5_x if np.isfinite(last5_x) else 0.0
        ret_5d = (c[-1] / c[-6] - 1) * 100 if n >= 6 and c[-6] > 0 else 0.0

        fresh = "None"
        if today_x >= 2 and np.isfinite(today_dp) and today_dp >= (dp_base + 5) and today_up:
            fresh = "Spike today"
        elif n >= 4:
            r3_x = _nm(dq[-3:]) / dq_ref if dq_ref > 0 else 0.0
            r3_dp = _nm(dp[-3:])
            up_days3 = int((ret_d[-3:] > 0).sum())
            ret3 = (c[-1] / c[-4] - 1) * 100 if c[-4] > 0 else 0.0
            if (np.isfinite(r3_x) and r3_x >= 2 and np.isfinite(r3_dp) and r3_dp >= (dp_base + 3)
                    and up_days3 >= 2 and ret3 > 0):
                fresh = "Spike (last 3D)"
        if fresh == "None" and last5_x >= 1.5 and net_flow_1m > 0 and ret_5d > 0:
            fresh = "Building (5D)"
        if is_new_listing:
            fresh = "None"                                   # too little history to compare against

        icons = []
        for i in range(max(0, n - 5), n):
            di = dq[i] / dq_ref if dq_ref and np.isfinite(dq[i]) else 0
            pi = ret_d[i] > 0
            if di >= 1.5 and pi:     icons.append("🟢")
            elif di >= 1.5 and not pi: icons.append("🔴")
            else:                    icons.append("⚪")
        last5_str = "".join(icons)

        acc_days = 0; dist_days = 0
        for i in range(max(0, n - 21), n):
            di = dq[i] / dq_ref if dq_ref and np.isfinite(dq[i]) else 0
            if di >= 1.2 and ret_d[i] > MOVE_THR:    acc_days += 1
            elif di >= 1.2 and ret_d[i] < -MOVE_THR: dist_days += 1

        ret_1w = (c[-1] / c[-6] - 1) * 100 if n >= 6 and c[-6] > 0 else 0.0
        ret_1m = (c[-1] / c[-21] - 1) * 100 if n >= 21 and c[-21] > 0 else 0.0
        # was 0.0 whenever <63 sessions (looked like a real "0% return"); now NaN = "not available"
        ret_3m = (c[-1] / c[-63] - 1) * 100 if n >= 63 and c[-63] > 0 else float("nan")

        to_1m = 0.0; to_3m = 0.0; tr_1m = 0.0; to_x = 0.0
        trades_per_cr = 0.0; close_vs_avg = 0.0; tr_known = False
        try:
            if "TURNOVER_LACS" in g.columns:
                to_arr = pd.to_numeric(g["TURNOVER_LACS"], errors="coerce").fillna(0).values / 100.0
                to_1m = float(to_arr[i1m:].sum()) if len(to_arr[i1m:]) else 0.0
                to_3m = float(to_arr[i3m:i1m].sum()) if len(to_arr[i3m:i1m]) else 0.0
                to_1m_avg = to_1m / max(1, len(to_arr[i1m:]))
                to_3m_avg = to_3m / max(1, len(to_arr[i3m:i1m])) if len(to_arr[i3m:i1m]) else 0.0
                to_x = to_1m_avg / to_3m_avg if to_3m_avg > 0 else 0.0
            if "NO_OF_TRADES" in g.columns:
                tr_arr = pd.to_numeric(g["NO_OF_TRADES"], errors="coerce").values
                tr_known = bool(np.isfinite(tr_arr[i1m:]).any())
                tr_1m = _nm(tr_arr[i1m:]) if tr_known else 0.0
                to_1m_avg_for_ratio = to_1m / max(1, len(to_arr[i1m:])) if to_1m > 0 else 0.0
                trades_per_cr = tr_1m / to_1m_avg_for_ratio if to_1m_avg_for_ratio > 0 else 0.0
            if "AVG_PRICE" in g.columns:
                ap_arr = pd.to_numeric(g["AVG_PRICE"], errors="coerce").values
                gaps = []
                for i in range(i1m, n):
                    if pd.notna(ap_arr[i]) and ap_arr[i] > 0:
                        gaps.append((c[i] - ap_arr[i]) / ap_arr[i] * 100)
                close_vs_avg = float(np.mean(gaps)) if gaps else 0.0
        except Exception:
            pass

        # circuit-locked: (almost) flat range with a big move - not a real, tradable accumulation
        with np.errstate(divide="ignore", invalid="ignore"):
            rng_d = np.where(c > 0, (h - l) / c * 100, 99.0)
        locked = (rng_d < 0.15) & (np.abs(ret_d) >= 1.8)
        circuit = bool(locked[-1] or locked[-5:].sum() >= 2)

        # ---- per-stock hard gates (market-relative ones are added after the loop) ----
        gf = []
        if n < 41 or n_base < MIN_BASE_SESSIONS:
            gf.append("history")
        if cov_1m < MIN_COV_1M or cov_b < MIN_COV_BASE or not np.isfinite(dq[-1]):
            gf.append("no_delivery")
        if not last_day_ok:
            gf.append("last_day_data")
        if turnover_cr < SIG_MIN_TURNOVER_CR: gf.append("turnover")
        if np.isfinite(dv_avg_1m) and dv_avg_1m < SIG_MIN_DELIV_VAL_CR: gf.append("deliv_value")
        if not np.isfinite(dv_avg_1m): gf.append("deliv_value")
        if price < SIG_MIN_PRICE: gf.append("penny")
        if tr_known and tr_1m < SIG_MIN_TRADES: gf.append("trades")
        if vmed > 0 and v[-1] < LOWVOL_FRAC * vmed: gf.append("low_volume_today")
        if circuit: gf.append("circuit")
        if str(sym).upper() in excl: gf.append("excluded:" + excl[str(sym).upper()])
        if setup == "Breakdown": gf.append("breakdown")
        if price < sma20 * 0.98 or dist_low < 2: gf.append("falling_knife")
        if np.isfinite(sma50) and price < sma50 * 0.95: gf.append("below_50dma")

        if is_new_listing:                                   # not enough sessions: say "no data", not 0
            entry_status, entry_zone, plan_status = "-", "-", "Recently listed: no trade plan yet."
            if n < 21: ret_1m = float("nan")
            if n < 6: ret_1w = float("nan")

        rows.append({
            "Symbol": sym, "Sector": sector_map.get(sym, "Unknown"),
            "Price": round(price, 2), "Chg_Pct": round(chg_pct, 2),
            "Deliv_Qty_X": round(deliv_qty_x, 2),
            "Deliv_Val_X_Adj": round(val_x, 2),
            "Deliv_Val_Avg_Cr": round(dv_avg_1m, 2) if np.isfinite(dv_avg_1m) else np.nan,
            "Deliv_Qty_1M": int(avg_dq_1m) if np.isfinite(avg_dq_1m) else 0,
            "Deliv_Qty_3M": int(avg_dq_3m) if np.isfinite(avg_dq_3m) else 0,
            "Deliv_Per_1M": round(deliv_per_1m, 1) if np.isfinite(deliv_per_1m) else 0.0,
            "Deliv_Per_3M": round(deliv_per_3m, 1) if np.isfinite(deliv_per_3m) else 0.0,
            "Deliv_Per_Chg": round(deliv_per_chg, 1),
            "Deliv_Qty_DoD": round(dq_dod_pct, 1),
            "Deliv_Per_DoD": round(dp_dod_pp, 2),
            "Deliv_3D_Ratio": round(dq_3d_ratio, 2),
            "Net_Flow_1M": round(net_flow_1m, 1), "Net_Flow_3M": round(net_flow_3m, 1),
            "Buy_Weeks": int(buy_weeks),
            "Fresh": fresh, "Last5": last5_str,
            "Last5_X": round(last5_x, 2), "Today_X": round(today_x, 2),
            "Acc_Days": int(acc_days), "Dist_Days": int(dist_days),
            "Setup": setup, "Stage": stage,
            "Range_Lo": round(rng_lo, 2), "Range_Hi": round(rng_hi, 2),
            "Range_Pct": round(rng_pct, 1),
            "Wide_Range": bool(wide_range),
            "ATR_Pct": round(atr_pct, 2), "RR_T1": round(rr_t1, 2), "RR_Net": round(rr_net, 2),
            "Resistance": round(res, 2) if np.isfinite(res) else np.nan,
            "Plan_Valid": bool(plan_valid), "Plan_Fail": ",".join(pf), "Actionable": bool(actionable),
            "Entry": round(entry, 2),
            "Entry_Low": round(entry_low, 2), "Entry_High": round(entry_high, 2),
            "Entry_Zone": entry_zone, "Entry_Status": entry_status,
            "Entry_Gap": round(entry_gap, 2),
            "SL": round(sl, 2), "Risk_Pct": round(risk_pct, 2),
            "T1": round(t1, 2), "T2": round(t2, 2), "T3": round(t3, 2),
            "Plan_Status": plan_status, "Avg_Turnover_Cr": round(turnover_cr, 2),
            "Ret_1W": round(ret_1w, 2), "Ret_1M": round(ret_1m, 2),  # NaN = not available
            "Ret_3M": round(ret_3m, 2) if np.isfinite(ret_3m) else np.nan,
            "Turnover_1M_Cr": round(to_1m, 2),
            "Turnover_3M_Cr": round(to_3m, 2),
            "Turnover_X": round(to_x, 2),
            "Trades_1M_Avg": int(tr_1m),
            "Trades_per_Cr": round(trades_per_cr, 1),
            "Close_vs_Avg": round(close_vs_avg, 2),
            "Is_New_Listing": bool(is_new_listing),
            "Has_Split_Adjust": bool(had_split),
            "Base_Sessions": int(n_base),
            "Delivery_Cov_1M": round(cov_1m * 100, 0),
            "_gf": gf, "_sma20": sma20, "_sma50": sma50, "_price": price,
            "_today_dq_x": today_x, "_today_up": today_up,
        })

    scr = pd.DataFrame(rows)
    if scr.empty:
        return scr

    # ================= market-relative layer + vectorised scoring =================
    liq = scr.Avg_Turnover_Cr >= SIG_MIN_TURNOVER_CR
    old_enough = liq & ~scr.Is_New_Listing           # a new listing has no 1M return yet
    ref = scr[old_enough] if old_enough.sum() >= 30 else scr
    mkt_ret_1m = float(ref.Ret_1M.median()) if len(ref) else 0.0
    scr["RS_Mkt_1M"] = (scr.Ret_1M - mkt_ret_1m).round(2)
    has50 = ref["_sma50"].notna()
    breadth50 = float((ref.loc[has50, "_price"] > ref.loc[has50, "_sma50"]).mean() * 100) if has50.any() else 50.0
    regime = "Bearish" if breadth50 < 35 else ("Bullish" if breadth50 > 55 else "Neutral")
    scr["Regime"] = regime

    # delivery-based components (60 pts)
    s_deliv = np.array([_tier(x, [(2.0, 25), (1.5, 18), (1.25, 10)]) for x in scr.Deliv_Val_X_Adj])
    s_dpct = np.array([_tier(x, [(8, 10), (5, 7), (3, 4)]) for x in scr.Deliv_Per_Chg])
    s_flow = np.array([_tier(x, [(40, 15), (25, 11), (12, 6)]) for x in scr.Net_Flow_1M])
    s_cons = np.array([_tier(x, [(4, 10), (3, 7)]) for x in scr.Buy_Weeks])
    # independent price-based components (30 pts) - these are NOT derived from the delivery series
    s_rs = np.array([_tier(x, [(6, 10), (3, 7), (1, 4)]) for x in scr.RS_Mkt_1M])
    p, s20, s50 = scr["_price"].values, scr["_sma20"].values, scr["_sma50"].values
    s_trend = np.where(p > s20, 4, 0) + np.where(np.isfinite(s50) & (p > s50), 3, 0) \
        + np.where(np.isfinite(s50) & (s20 > s50), 3, 0)
    s_struct = s_rs + s_trend                                   # 20
    s_setup = np.where(scr.Setup == "Breakout", 10, np.where(scr.Setup == "In range (base)", 6, 0))
    # activity (10): today's delivery above baseline on an up day + NSE turnover (independent source)
    s_act = np.where((scr["_today_dq_x"] >= 1.2) & scr["_today_up"], 5, 0) + np.where(scr.Turnover_X >= 1.3, 5, 0)
    score = s_deliv + s_dpct + s_flow + s_cons + s_struct + s_setup + s_act

    scr["Score_Delivery"], scr["Score_DeliveryPct"], scr["Score_Flow"] = s_deliv, s_dpct, s_flow
    scr["Score_Trend"], scr["Score_Setup"] = s_cons, s_setup
    scr["Score_Structure"], scr["Score_Activity"] = s_struct, s_act
    scr["Score"] = score.astype(int)

    # market-relative / confirmation gates
    gf = scr["_gf"].tolist()
    indep = (s_struct + s_setup)
    for i in range(len(scr)):
        if scr.RS_Mkt_1M.iat[i] < -2: gf[i] = gf[i] + ["lagging_market"]
        if indep[i] < 12:             gf[i] = gf[i] + ["no_price_confirmation"]
    scr["Gate_Fail"] = [",".join(x) for x in gf]
    passed = np.array([len(x) == 0 for x in gf])

    thr = ACC_MIN_SCORE + (BEAR_EXTRA if regime == "Bearish" else 0)
    cand = (passed & (scr.Score >= thr) & (scr.Net_Flow_1M >= 12)
            & (scr.Deliv_Val_X_Adj >= 1.25)).values
    cap_n = int(np.clip(round(MAX_SIGNAL_PCT * len(scr)), MAX_SIGNALS_MIN, MAX_SIGNALS_MAX))
    rank = pd.Series(np.nan, index=scr.index)
    if cand.any():
        order = scr[cand].sort_values(["Score", "Deliv_Val_X_Adj"], ascending=False).index
        rank.loc[order] = np.arange(1, len(order) + 1)
    scr["Signal_Rank"] = rank
    is_acc = cand & (rank.fillna(1e9) <= cap_n).values
    strong = (is_acc & (scr.Score >= STRONG_MIN_SCORE).values & (scr.Net_Flow_1M >= 30).values
              & (scr.Buy_Weeks >= 3).values & (scr.Deliv_Val_X_Adj >= 1.5).values
              & (scr.Stage != "Extended (already ran)").values & (regime != "Bearish"))
    data_bad = scr.Gate_Fail.str.contains("history|no_delivery|last_day_data", regex=True).values
    sig = np.select(
        [strong, is_acc, data_bad, (scr.Score >= 25).values, (scr.Net_Flow_1M < -15).values],
        ["Strong Accumulation", "Accumulation", "Insufficient data", "Neutral", "Distribution"],
        default="Low volume (ignore)")
    scr["Signal"] = sig
    scr["Tier_Note"] = _tier_notes(scr, thr, regime, cap_n)
    scr["Score_Version"] = SCORE_VERSION
    try:
        scr["Valid_Until"] = _holidays.valid_until(last_date, SIGNAL_VALID_SESSIONS)
    except Exception:
        scr["Valid_Until"] = ""
    scr["Time_Stop_Days"] = TIME_STOP_SESSIONS
    scr["Actionable"] = scr["Actionable"] & scr.Signal.isin(ACC_SIGNALS)

    scr = scr.drop(columns=[c for c in scr.columns if c.startswith("_")])

    buy = np.select(
        [(scr.Buy_Weeks >= 3) & (scr.Net_Flow_1M > 10), (scr.Buy_Weeks >= 2) & (scr.Net_Flow_1M > 0),
         (scr.Buy_Weeks <= 1) & (scr.Net_Flow_1M < 0)],
        ["Continuing", "Just started", "Not buying"], default="Fading")
    scr["Buying_Status"] = buy

    if min_turnover_cr and min_turnover_cr > 0:
        scr = scr[scr.Avg_Turnover_Cr >= min_turnover_cr]
    scr = scr.reset_index(drop=True)
    gate_counts = {}
    for s_ in scr.Gate_Fail:
        for k in (x.split(":")[0] for x in s_.split(",") if x):
            gate_counts[k] = gate_counts.get(k, 0) + 1
    scr.attrs["stats"] = {"excluded_non_eq": int(excluded_non_eq), "regime": regime,
                          "breadth50": round(breadth50, 1), "last_day_delivery_cov": round(last_day_cov * 100, 1),
                          "last_day_ok": bool(last_day_ok), "signal_cap": cap_n, "gate_counts": gate_counts,
                          "score_version": SCORE_VERSION}
    return scr


def symbol_view(hist, symbol, adjust=True):
    if hist is None or hist.empty:
        return pd.DataFrame()
    g = hist[hist.Symbol == symbol].sort_values("Date").reset_index(drop=True).copy()
    if g.empty:
        return g
    if adjust:
        g, _ = _adjust_splits(g)
    if "DELIV_PER" not in g.columns or g.DELIV_PER.isna().all():
        g["DELIV_PER"] = (g.DELIV_QTY / g.TTL_TRD_QNTY * 100).round(2)
    return g


def weekly_flows(g, n=12):
    if g is None or g.empty or "Date" not in g.columns:
        return []
    g = g.sort_values("Date").reset_index(drop=True).copy()
    g["Date"] = pd.to_datetime(g["Date"], errors="coerce")
    g = g.dropna(subset=["Date"])
    if g.empty:
        return []
    g["Week"] = g.Date.dt.to_period("W").dt.start_time
    out = []
    for wk, grp in g.groupby("Week", sort=True):
        up = grp.CLOSE_PRICE > grp.PREV_CLOSE
        dn = grp.CLOSE_PRICE < grp.PREV_CLOSE
        net = float(grp.DELIV_QTY.where(up, 0).sum() - grp.DELIV_QTY.where(dn, 0).sum())
        out.append((wk, net))
    return out[-n:]


def sector_rotation(pool):
    if pool is None or pool.empty:
        return pd.DataFrame()
    for c in ["Sector", "Signal", "Net_Flow_1M", "Net_Flow_3M"]:
        if c not in pool.columns:
            return pd.DataFrame()
    d = pool.copy()
    d["Sector"] = d["Sector"].fillna("Unknown").astype(str).str.strip()
    d.loc[d.Sector.isin(["", "nan", "None", "NaN"]), "Sector"] = "Unknown"
    _known = d[d.Sector != "Unknown"]
    if not _known.empty:          # "Unknown" is not a real sector - keep it out of rotation
        d = _known
    for c in ["Net_Flow_1M", "Net_Flow_3M", "Deliv_Qty_X", "Ret_1W", "Ret_1M", "Ret_3M"]:
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    d["_is_acc"] = d.Signal.isin(ACC_SIGNALS)
    d["_is_str"] = d.Signal.eq("Strong Accumulation")
    d["_is_cont"] = (d["Buying_Status"].eq("Continuing")
                     if "Buying_Status" in d.columns else pd.Series(False, index=d.index))
    d["_is_fresh"] = (d["Fresh"].isin(FRESH_SET)
                      if "Fresh" in d.columns else pd.Series(False, index=d.index))
    agg = {"Stocks": ("Symbol", "count"), "Accumulating": ("_is_acc", "sum"),
           "Strong": ("_is_str", "sum"), "Continuing": ("_is_cont", "sum"),
           "Fresh": ("_is_fresh", "sum"), "Flow_1M": ("Net_Flow_1M", "mean"),
           "Flow_Prev": ("Net_Flow_3M", "mean")}
    if "Deliv_Qty_X" in d.columns:
        agg["Deliv_Qty_X"] = ("Deliv_Qty_X", "mean")
    for c in ["Ret_1W", "Ret_1M", "Ret_3M"]:
        if c in d.columns:
            agg[c] = (c, "median")
    g = d.groupby("Sector", dropna=False).agg(**agg).reset_index()
    g["Acc_Pct"] = (100 * g.Accumulating / g.Stocks.replace(0, np.nan)).round(0).fillna(0).astype(int)
    g["Flow_1M"] = g.Flow_1M.round(2)
    g["Flow_Prev"] = g.Flow_Prev.round(2)
    g["Flow_Chg"] = (g.Flow_1M - g.Flow_Prev).round(2)

    def _q(row):
        f, ch = row.Flow_1M, row.Flow_Chg
        if pd.isna(f) or pd.isna(ch): return "Lagging"
        if f >= 0 and ch >= 0: return "Leading"
        if f < 0 and ch >= 0: return "Improving"
        if f >= 0 and ch < 0: return "Weakening"
        return "Lagging"
    g["Quadrant"] = g.apply(_q, axis=1)
    cols = ["Sector", "Quadrant", "Stocks", "Accumulating", "Strong", "Continuing", "Fresh",
            "Acc_Pct", "Flow_1M", "Flow_Prev", "Flow_Chg", "Deliv_Qty_X",
            "Ret_1W", "Ret_1M", "Ret_3M"]
    cols = [c for c in cols if c in g.columns]
    return g[cols].sort_values(["Flow_Chg", "Flow_1M"], ascending=False).reset_index(drop=True)


def _trend_label(p, d50, d200, short=False):
    a50 = bool(d50) and p > d50
    a200 = bool(d200) and p > d200
    if a200 and a50:
        return "🟢 Bullish (above 50 & 200 DMA)"
    if a200:
        return "🟡 Cautious (above 200, below 50)" if not short else "🟡 Cautious"
    if a50:
        return "🟡 Recovering (above 50, below 200)" if not short else "🟡 Recovering"
    return "🔴 Bearish (below 50 & 200 DMA)" if not short else "🔴 Bearish"


def market_breadth(hist, scr, nifty=None, long_stats=None):
    out = {
        "total": 0, "total_20": 0, "total_50": 0, "total_200": 0,
        "above_20dma": 0, "above_50dma": 0, "above_200dma": 0,
        "advances": 0, "declines": 0,
        "breadth_pct_20": 0.0, "breadth_pct_50": 0.0,
        "breadth_pct_200": None,
        "ad_ratio": 0.0,
        "nifty_price": 0.0, "nifty_20dma": 0.0, "nifty_50dma": 0.0, "nifty_200dma": 0.0,
        "nifty_trend": "-",
        "nifty_source": "-",
    }
    if hist is None or hist.empty:
        return out
    h = hist.copy()
    h["Date"] = pd.to_datetime(h["Date"], errors="coerce")
    h = h.dropna(subset=["Date", "CLOSE_PRICE"])
    if h.empty:
        return out
    last_day = h.Date.max()

    univ = None     # breadth only on the liquid screener universe (not every illiquid BE stock)
    if scr is not None and not scr.empty and "Symbol" in scr.columns:
        univ = set(scr.Symbol)
        if "Avg_Turnover_Cr" in scr.columns:          # same stocks the market regime is worked out from
            liq = scr.Avg_Turnover_Cr >= SIG_MIN_TURNOVER_CR
            if "Is_New_Listing" in scr.columns:
                liq &= ~scr.Is_New_Listing.astype(bool)
            if liq.sum() >= 30:
                univ = set(scr.Symbol[liq])
    if scr is not None and not scr.empty and "Chg_Pct" in scr.columns:
        out["advances"] = int((scr.Chg_Pct > 0).sum())
        out["declines"] = int((scr.Chg_Pct < 0).sum())
        tot = max(1, out["advances"] + out["declines"])
        out["ad_ratio"] = round(out["advances"] / tot * 100, 1)

    counts = {20: 0, 50: 0, 200: 0}
    denom = {20: 0, 50: 0, 200: 0}
    for sym, g in h.groupby("Symbol", sort=False):
        if univ is not None and sym not in univ:
            continue
        g = g.sort_values("Date")
        if g.Date.iloc[-1] != last_day:        # not traded on last session -> stale
            continue
        g, _ = _adjust_splits(g)
        c = g["CLOSE_PRICE"].astype(float).values
        for w in (20, 50, 200):
            if len(c) >= w:
                denom[w] += 1
                if c[-1] > c[-w:].mean():
                    counts[w] += 1

    if denom[200] == 0 and long_stats is not None and not long_stats.empty and "Above_200DMA" in long_stats.columns:
        try:      # 65 sessions can't give a 200DMA; use the Action-built long_stats (only if reasonably fresh)
            ls_asof = pd.to_datetime(long_stats["LT_Asof"].iloc[0])
            if abs((last_day - ls_asof).days) <= 5:
                ls = long_stats[long_stats.Above_200DMA.notna()]
                if univ is not None:
                    ls = ls[ls.Symbol.isin(univ)]
                if len(ls):
                    counts[200] = int((ls.Above_200DMA == 1).sum())
                    denom[200] = int(len(ls))
        except Exception:
            pass
    out["above_20dma"], out["above_50dma"], out["above_200dma"] = counts[20], counts[50], counts[200]
    out["total_20"], out["total_50"], out["total_200"] = denom[20], denom[50], denom[200]
    out["total"] = denom[20]
    out["breadth_pct_20"] = round(100 * counts[20] / max(1, denom[20]), 1)
    out["breadth_pct_50"] = round(100 * counts[50] / max(1, denom[50]), 1)
    if denom[200] > 0:
        out["breadth_pct_200"] = round(100 * counts[200] / denom[200], 1)

    # Real Nifty (Yahoo), trimmed to the same as-of date as the bhavcopy data
    try:
        if nifty is not None and not nifty.empty and "Close" in nifty.columns:
            nf = nifty[pd.to_datetime(nifty["Date"]) <= last_day] if "Date" in nifty.columns else nifty
            nc = nf["Close"].astype(float).values
            if len(nc) >= 20:
                out["nifty_price"] = round(float(nc[-1]), 2)
                out["nifty_20dma"] = round(float(nc[-20:].mean()), 2)
                d50 = float(nc[-50:].mean()) if len(nc) >= 50 else None
                d200 = float(nc[-200:].mean()) if len(nc) >= 200 else None
                out["nifty_50dma"] = round(d50, 2) if d50 else 0.0
                out["nifty_200dma"] = round(d200, 2) if d200 else 0.0
                out["nifty_trend"] = _trend_label(nc[-1], d50, d200)
                out["nifty_source"] = "Yahoo / NSE"
                if "Date" in nf.columns:
                    out["nifty_asof"] = str(pd.Timestamp(pd.to_datetime(nf["Date"]).iloc[-1]).date())
                return out
    except Exception:
        pass

    try:     # fallback: median stock price (weak proxy, clearly labelled)
        grp = h.groupby("Date")["CLOSE_PRICE"].median().reset_index().sort_values("Date")
        nc = grp["CLOSE_PRICE"].values
        if len(nc):
            out["nifty_price"] = round(float(nc[-1]), 2)
            d50 = float(nc[-50:].mean()) if len(nc) >= 50 else None
            d200 = float(nc[-200:].mean()) if len(nc) >= 200 else None
            if len(nc) >= 20:
                out["nifty_20dma"] = round(float(nc[-20:].mean()), 2)
            out["nifty_50dma"] = round(d50, 2) if d50 else 0.0
            out["nifty_200dma"] = round(d200, 2) if d200 else 0.0
            out["nifty_trend"] = _trend_label(nc[-1], d50, d200, short=True)
            out["nifty_source"] = "median (fallback)"
    except Exception:
        pass
    return out


# ============ LONG-TERM STATS (200DMA / 52W) ============ #
LONG_STATS_CSV = os.path.join(DATA_DIR, "long_stats.csv")
LONG_DAYS = 260
MONTHLY_CSV = "monthly_volume.csv.gz"
MONTHLY_KEEP = 12


def monthly_volume(g, months=MONTHLY_KEEP):
    """One stock's volume month by month (split-adjusted): Month, Sessions, Shares, Cr, Deliv."""
    g = g.sort_values("Date").reset_index(drop=True)
    g, _ = _adjust_splits(g)
    g = g.dropna(subset=["TTL_TRD_QNTY", "CLOSE_PRICE"])
    if g.empty:
        return pd.DataFrame(columns=["Month", "Sessions", "Shares", "Cr", "Deliv"])
    d = pd.DataFrame({"Month": pd.to_datetime(g.Date).dt.strftime("%Y-%m").values, "Shares": g.TTL_TRD_QNTY.values,
                      "Cr": (g.TTL_TRD_QNTY * g.CLOSE_PRICE / 1e7).values, "Deliv": g.DELIV_QTY.values})
    m = d.groupby("Month").agg(Sessions=("Shares", "size"), Shares=("Shares", "sum"), Cr=("Cr", "sum"),
                               Deliv=("Deliv", "sum")).reset_index()
    return m.tail(months)


def save_monthly_volume(hist_long):
    """Daily job: 12 months of volume for every stock that still trades. Returns rows written.
    The oldest month of the download starts in the middle, so it is left out."""
    if hist_long is None or hist_long.empty:
        return 0
    dates = pd.to_datetime(hist_long.Date)
    first = dates.min()
    live = set(hist_long.Symbol[dates >= sorted(dates.unique())[-min(6, dates.nunique())]])
    part = f"{first:%Y-%m}" if first.day > 5 else ""
    out = []
    for sym, g in hist_long[hist_long.Symbol.isin(live)].groupby("Symbol", sort=False):
        m = monthly_volume(g, months=MONTHLY_KEEP + 1)
        m = m[m.Month != part].tail(MONTHLY_KEEP)
        out.append(m.assign(Symbol=sym))
    if not out:
        return 0
    d = pd.concat(out, ignore_index=True)
    d[["Shares", "Cr", "Deliv"]] = d[["Shares", "Cr", "Deliv"]].round(2)
    os.makedirs(DATA_DIR, exist_ok=True)
    d.to_csv(os.path.join(DATA_DIR, MONTHLY_CSV), index=False, compression={"method": "gzip", "mtime": 0})
    return len(d)


def compute_long_stats(hist_long, min_sessions=50):
    """Per-symbol 200DMA + 52-week stats from ~1y of bhavcopy (split-adjusted, EQ-only symbols)."""
    if hist_long is None or hist_long.empty:
        return pd.DataFrame()
    h = hist_long.copy()
    if "SERIES" in h.columns:
        bad = set(h.loc[h["SERIES"].astype(str) != "EQ", "Symbol"])
        h = h[~h.Symbol.isin(bad)]
    h["Date"] = pd.to_datetime(h["Date"], errors="coerce")
    h = h.dropna(subset=["Date", "CLOSE_PRICE"])
    if h.empty:
        return pd.DataFrame()
    asof = pd.Timestamp(h.Date.max())
    rows = []
    for sym, g in h.groupby("Symbol", sort=False):
        g = g.sort_values("Date")
        if g.Date.iloc[-1] != asof:
            continue
        g, _ = _adjust_splits(g)
        c = g["CLOSE_PRICE"].astype(float).values
        n = len(c)
        if n < min_sessions:
            continue
        hi = float(g["HIGH_PRICE"].astype(float).values[-252:].max())
        lo = float(g["LOW_PRICE"].astype(float).values[-252:].min())
        has200 = n >= 200
        d200 = float(c[-200:].mean()) if has200 else np.nan
        rows.append({
            "Symbol": sym, "Sessions_LT": int(n),
            "Dist_200DMA": round((c[-1] / d200 - 1) * 100, 2) if has200 else np.nan,
            "Above_200DMA": (1.0 if c[-1] > d200 else 0.0) if has200 else np.nan,
            "High_52W": round(hi, 2), "Low_52W": round(lo, 2),
            "From_52W_High": round((c[-1] / hi - 1) * 100, 2) if hi > 0 else np.nan,
            "From_52W_Low": round((c[-1] / lo - 1) * 100, 2) if lo > 0 else np.nan,
            "LT_Asof": f"{asof:%Y-%m-%d}",
        })
    return pd.DataFrame(rows)


def save_long_stats(df):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        df.to_csv(LONG_STATS_CSV, index=False)
        return True
    except Exception:
        return False


def load_long_stats():
    try:
        if os.path.exists(LONG_STATS_CSV):
            return pd.read_csv(LONG_STATS_CSV)
    except Exception:
        pass
    return pd.DataFrame()


def merge_long_stats(scr, ls):
    if scr is None or scr.empty or ls is None or ls.empty:
        return scr
    attrs = dict(getattr(scr, "attrs", {}))
    cols = ["Symbol", "Dist_200DMA", "Above_200DMA", "From_52W_High", "From_52W_Low", "Sessions_LT"]
    cols = [c for c in cols if c in ls.columns]
    out = scr.drop(columns=[c for c in cols if c != "Symbol" and c in scr.columns]).merge(
        ls[cols], on="Symbol", how="left")
    out.attrs = attrs
    return _apply_long_trend_gate(out)


def _apply_long_trend_gate(out):
    """Stocks far below their 200DMA cannot be Accumulation (needs long_stats; no-op when missing)."""
    try:
        if "Dist_200DMA" not in out.columns or "Signal" not in out.columns:
            return out
        bad = out.Signal.isin(ACC_SIGNALS) & (pd.to_numeric(out.Dist_200DMA, errors="coerce") < -10)
        if bad.any():
            out.loc[bad, "Signal"] = "Neutral"
            if "Gate_Fail" in out.columns:
                out.loc[bad, "Gate_Fail"] = (out.loc[bad, "Gate_Fail"].astype(str) + ",below_200dma").str.lstrip(",")
            if "Signal_Rank" in out.columns:
                out.loc[bad, "Signal_Rank"] = np.nan
    except Exception:
        pass
    return out


# ============ SIGNAL LOG ============ #
def load_signal_log():
    if not os.path.exists(SIGNALS_CSV):
        return pd.DataFrame()
    try:
        df = pd.read_csv(SIGNALS_CSV)
        if "signal" in df.columns:                 # old logs held every stock; only accumulation rows are signals
            df = df[df["signal"].isin(ACC_SIGNALS)]
        if "ver" in df.columns:
            df["ver"] = df["ver"].fillna("v11")
        if "run_date" in df.columns:
            df["run_date"] = pd.to_datetime(df["run_date"], errors="coerce")
        return df.reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


LOG_COLS = ["run_date", "symbol", "signal", "score", "price", "entry", "sl", "t1", "t2", "t3", "ver",
            "stage", "setup", "fresh", "regime", "entry_status", "entry_low", "entry_high", "valid_until",
            "rr_net", "atr_pct", "buying_status", "deliv_val_x", "net_flow", "buy_weeks", "rs_mkt_1m",
            "signal_age", "plan_valid", "actionable", "sector"]


def log_gaps(session_dates, lookback: int = 30, log_path: str | None = None) -> list:
    """Trading sessions (from the loaded bhavcopy history) in the last `lookback` that have no run in the signal log.
    Only looks after the first logged day, so a young log is not reported as 'missing'."""
    try:
        path = log_path or SIGNALS_CSV
        if not os.path.exists(path):
            return []
        logged = set(pd.read_csv(path, usecols=["run_date"])["run_date"].astype(str))
        if not logged:
            return []
        first = min(logged)
        days = [str(pd.Timestamp(d).date()) for d in sorted(set(pd.to_datetime(list(session_dates))))][-lookback:]
        return [d for d in days if d > first and d not in logged]
    except Exception:
        return []


def backfill_signal_log(hist, sector_map, min_turnover_cr, max_days: int = 5) -> list:
    """A day the daily job missed is rebuilt from the history as it was on that day (no deals / re-entry context)
    and logged. Returns the dates filled. Never raises."""
    filled = []
    try:
        gaps = log_gaps(hist.Date.unique())[-max_days:]
        for d in gaps:
            h = hist[pd.to_datetime(hist.Date) <= pd.Timestamp(d)]
            if h.Date.nunique() < 40:
                continue
            scr_d = compute_screener(h.reset_index(drop=True), (), min_turnover_cr, sector_map)
            if scr_d is not None and not scr_d.empty and log_signals(scr_d, pd.Timestamp(d)):
                filled.append(d)
    except Exception:
        pass
    return filled


def log_signals(scr, asof):
    """Log ONLY accumulation signals, with the context needed to analyse later which filter works.
    Only the daily job should call this (the app must stay read-only: Streamlit Cloud disk is ephemeral)."""
    if scr is None or scr.empty:
        return 0
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        rd = str(pd.Timestamp(asof).date())
        rows = []
        for _, r in scr[scr["Signal"].isin(ACC_SIGNALS)].iterrows():
            rows.append({
                "run_date": rd,
                "symbol": str(r.get("Symbol", "")),
                "signal": str(r.get("Signal", "")),
                "score": int(r.get("Score", 0) or 0),
                "price": float(r.get("Price", 0) or 0),
                "entry": float(r.get("Entry", 0) or 0),
                "sl": float(r.get("SL", 0) or 0),
                "t1": float(r.get("T1", 0) or 0),
                "t2": float(r.get("T2", 0) or 0),
                "t3": float(r.get("T3", 0) or 0),
                "ver": SCORE_VERSION,
                "stage": str(r.get("Stage", "")), "setup": str(r.get("Setup", "")),
                "fresh": str(r.get("Fresh", "")), "regime": str(r.get("Regime", "")),
                "entry_status": str(r.get("Entry_Status", "")),
                "entry_low": float(r.get("Entry_Low", 0) or 0), "entry_high": float(r.get("Entry_High", 0) or 0),
                "valid_until": str(r.get("Valid_Until", "")),
                "rr_net": float(r.get("RR_Net", 0) or 0), "atr_pct": float(r.get("ATR_Pct", 0) or 0),
                "buying_status": str(r.get("Buying_Status", "")),
                "deliv_val_x": float(r.get("Deliv_Val_X_Adj", 0) or 0),
                "net_flow": float(r.get("Net_Flow_1M", 0) or 0), "buy_weeks": int(r.get("Buy_Weeks", 0) or 0),
                "rs_mkt_1m": float(r.get("RS_Mkt_1M", 0) or 0),
                "signal_age": int(r.get("Signal_Age", 1) or 1),
                "plan_valid": bool(r.get("Plan_Valid", False)), "actionable": bool(r.get("Actionable", False)),
                "sector": str(r.get("Sector", "")),
            })
        new_df = pd.DataFrame(rows, columns=LOG_COLS)
        if os.path.exists(SIGNALS_CSV):
            old = pd.read_csv(SIGNALS_CSV)
            old = old[old["run_date"].astype(str) != rd]
            combined = pd.concat([old, new_df], ignore_index=True)
        else:
            combined = new_df
        combined = combined[combined["signal"].isin(ACC_SIGNALS)]      # purge old non-accumulation rows
        if "ver" in combined.columns:
            combined["ver"] = combined["ver"].fillna("v11")
        try:
            combined["_d"] = pd.to_datetime(combined["run_date"], errors="coerce")
            cutoff = pd.Timestamp(asof) - pd.Timedelta(days=180)
            combined = combined[combined["_d"] >= cutoff].drop(columns=["_d"])
        except Exception:
            pass
        extra = [c for c in combined.columns if c not in LOG_COLS]
        combined[LOG_COLS + extra].to_csv(SIGNALS_CSV, index=False)
        return len(rows)
    except Exception as ex:
        print("Signal log write failed:", repr(ex))
        return 0


def signal_outcomes(hist):
    """Per logged signal: did the trade actually trigger, and did it hit SL / T1 / T2 / T3 afterwards?
    (Now goes through the same simulator as the dashboard, so entry trigger, splits, expiry are respected.)"""
    od = outcome_dashboard(hist, current_only=False, dedupe=False)
    if od is None or od.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "run_date": od.run_date, "symbol": od.symbol,
        "hit_sl": (od.status == "SL").astype(int),
        "hit_t1": od.hit_t1.astype(int), "hit_t2": od.hit_t2.astype(int), "hit_t3": od.hit_t3.astype(int),
        "days_tracked": od.days_tracked.astype(int),
    })


def _episodes(dates, gap_days):
    """Group dates into episodes: dates <= gap_days apart belong to the same episode."""
    eps = []
    for x in sorted(set(pd.Timestamp(d) for d in dates)):
        if eps and (x - eps[-1][-1]).days <= gap_days:
            eps[-1].append(x)
        else:
            eps.append([x])
    return eps


def _signal_age(scr, log, asof):
    """Consecutive logged sessions (same scoring version) the symbol has been a signal, today = 1.
    0 for non-signals. Old-version log rows are ignored so v11 history cannot inflate the age."""
    ages = np.where(scr.Signal.isin(ACC_SIGNALS), 1, 0)
    try:
        if "ver" not in log.columns:
            return ages
        lg = log[log["ver"].astype(str) == SCORE_VERSION].copy()
        lg["run_date"] = pd.to_datetime(lg["run_date"], errors="coerce")
        a = pd.Timestamp(asof).normalize()
        lg = lg[lg.run_date < a].dropna(subset=["run_date"])
        if lg.empty:
            return ages
        cal = sorted(lg.run_date.unique())                       # logged sessions, oldest -> newest
        by_day = {d: set(g.symbol) for d, g in lg.groupby("run_date")}
        out = []
        for sym, base in zip(scr.Symbol, ages):
            if base == 0:
                out.append(0)
                continue
            k = 1
            for d in reversed(cal):
                if sym in by_day[d]:
                    k += 1
                else:
                    break
            out.append(k)
        return np.array(out)
    except Exception:
        return ages


def reentry_stats(scr, asof, outcomes=None, window_days=120, gap_days=7):
    """Re-entry = stock showed an accumulation signal, went quiet for > gap_days, and is back.
    Consecutive days of the same signal are ONE episode, not a repeat.
    Today's own row (if already logged) is ignored, so call order doesn't matter."""
    if scr is None or scr.empty:
        return scr
    attrs = dict(getattr(scr, "attrs", {}))
    out = scr.copy()
    out["Reentry"] = "🆕 First time"
    out["Appearances_120D"] = 1
    out["Days_Since_First"] = 0
    out["Signal_Age"] = np.where(out.Signal.isin(ACC_SIGNALS), 1, 0)
    log = load_signal_log()
    if log.empty or "run_date" not in log.columns:
        out["New_Signal"] = out.Signal_Age.eq(1)
        out.attrs = attrs
        return out
    out["Signal_Age"] = _signal_age(out, log, asof)
    out["New_Signal"] = out.Signal_Age.eq(1)
    log["run_date"] = pd.to_datetime(log["run_date"], errors="coerce")
    asof_ts = pd.Timestamp(asof).normalize()
    recent = log[(log.run_date >= asof_ts - pd.Timedelta(days=window_days))
                 & (log.run_date < asof_ts)].dropna(subset=["run_date"])
    if recent.empty:
        out.attrs = attrs
        return out

    sl_hits = {}
    if outcomes is not None and not outcomes.empty and "hit_sl" in outcomes.columns:
        oc = outcomes[outcomes.hit_sl == 1]
        for sym, g in oc.groupby("symbol"):
            sl_hits[sym] = set(pd.to_datetime(g.run_date))

    info = {}
    for sym, g in recent.groupby("symbol"):
        eps = _episodes(g.run_date, gap_days)
        continuing = (asof_ts - eps[-1][-1]).days <= gap_days
        prior = eps[:-1] if continuing else eps
        first_seen = eps[0][0]
        flag, n_app = "🆕 First time", 1
        if prior:
            prior_dates = {d for ep in prior for d in ep}
            if prior_dates & sl_hits.get(sym, set()):
                flag = "🔁 SL hit earlier"
            elif len(prior) >= 2:
                flag = "🔁 Repeat"
            else:
                flag = "🔁 Second chance"
            n_app = len(prior) + 1
        info[sym] = (flag, n_app, int((asof_ts - first_seen).days))

    out["Reentry"] = out.Symbol.map(lambda s_: info[s_][0] if s_ in info else "🆕 First time")
    out["Appearances_120D"] = out.Symbol.map(lambda s_: info[s_][1] if s_ in info else 1).astype(int)
    out["Days_Since_First"] = out.Symbol.map(lambda s_: info[s_][2] if s_ in info else 0).astype(int)
    out.attrs = attrs
    return out


def reentry_history(symbol, limit=20, outcomes=None):
    log = load_signal_log()
    if log.empty:
        return pd.DataFrame()
    d = log[log.symbol == symbol].sort_values("run_date", ascending=False).head(limit).copy()
    if d.empty:
        return pd.DataFrame()
    d["run_date"] = pd.to_datetime(d["run_date"], errors="coerce")
    hit = set()
    if outcomes is not None and not outcomes.empty and "hit_sl" in outcomes.columns:
        m = outcomes[(outcomes.symbol == symbol) & (outcomes.hit_sl == 1)]
        hit = set(pd.to_datetime(m.run_date))
    d["SL_Hit"] = d["run_date"].isin(hit)
    try:
        d["Date"] = d["run_date"].dt.strftime("%d %b %Y")
        d = d.rename(columns={"signal": "Signal", "score": "Score",
                              "price": "Price", "entry": "Entry", "sl": "SL"})
        return d[["Date", "Signal", "Score", "Price", "Entry", "SL", "SL_Hit"]]
    except Exception:
        return d


def compute_10d_bhavcopy(hist, sector_map=None):
    """Security-wise 10-session activity view from NSE bhavcopy.
    Returns need 11 closes (10 sessions of change); volume / delivery stats use the last 10 sessions only."""
    if hist is None or hist.empty:
        return pd.DataFrame()
    h = hist.copy()
    if "SERIES" in h.columns:                      # BE series delivery is forced 100% -> misleading
        h = h[h["SERIES"].astype(str) == "EQ"]
    h["Date"] = pd.to_datetime(h["Date"], errors="coerce")
    h = h.dropna(subset=["Date", "Symbol", "CLOSE_PRICE"]).sort_values(["Symbol", "Date"])
    dates = sorted(h.Date.unique())[-22:]          # 22 closes = 21 sessions of change = the 1M return
    h = h[h.Date.isin(dates)].copy()
    if h.empty:
        return pd.DataFrame()
    rows = []
    sector_map = sector_map or {}
    for sym, g in h.groupby("Symbol", sort=False):
        g = g.sort_values("Date").copy()
        if {"PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "DELIV_QTY"}.issubset(g.columns):
            try:                                     # split / bonus inside the window must not look like a -50% crash
                g, _ = _adjust_splits(g)
            except Exception:
                pass
        g10_n = g.tail(11)
        if len(g10_n) < 6:
            continue
        close_all = pd.to_numeric(g.CLOSE_PRICE, errors="coerce")
        g10 = g.tail(10)
        close = pd.to_numeric(g10.CLOSE_PRICE, errors="coerce")
        qty = pd.to_numeric(g10.TTL_TRD_QNTY, errors="coerce").fillna(0)
        dp = pd.to_numeric(g10.DELIV_PER, errors="coerce")
        turn = qty * close / 1e7
        price = float(close.iloc[-1])

        def ret(n):          # n-session return: close today vs close n sessions ago
            if len(close_all) <= n:
                n = len(close_all) - 1
            base = float(close_all.iloc[-1 - n])
            return float((close_all.iloc[-1] / base - 1) * 100) if base > 0 else 0.0
        def ret_1m():        # same window as the screener's Ret_1M (c[-21]); NaN when history is shorter
            if len(close_all) <= 20:
                return np.nan
            base = float(close_all.iloc[-21])
            return float((close_all.iloc[-1] / base - 1) * 100) if base > 0 else np.nan
        avg_vol = float(qty.mean())
        latest_vol = float(qty.iloc[-1])
        avg_turn = float(turn.mean())
        deliv_trend = float(dp.iloc[-1] - dp.mean()) if dp.notna().any() and pd.notna(dp.iloc[-1]) else 0.0
        positive = int((close_all.diff().tail(10) > 0).sum())
        active = int((qty > qty.mean()).sum())
        dscore = float(dp.fillna(0).mean()) / 100 * 25
        volscore = min(25.0, max(0.0, (latest_vol / avg_vol if avg_vol else 0) * 12.5))
        ret_score = min(30.0, max(0.0, (ret(10) + 10) * 1.5))
        cons_score = min(20.0, active * 2.0)
        score = round(min(100.0, dscore + volscore + ret_score + cons_score), 1)
        rows.append({"Symbol": sym, "Sector": sector_map.get(str(sym).upper(), "Other"),
                     "Price": price, "Ret_1D": ret(1), "Ret_3D": ret(3), "Ret_5D": ret(5),
                     "Ret_10D": ret(10), "Ret_1M": ret_1m(), "Avg_Vol_10D": avg_vol, "Latest_Vol": latest_vol,
                     "Vol_vs_Avg": latest_vol / avg_vol if avg_vol else 0.0,
                     "Delivery_Pct": float(dp.iloc[-1]) if pd.notna(dp.iloc[-1]) else 0.0,
                     "Delivery_Trend": deliv_trend, "Turnover_10D_Cr": avg_turn,
                     "Activity_Score": score, "Positive_Days": positive, "Active_Days": active,
                     "Liquidity": "Liquid" if avg_turn >= 10 else "Thin"})
    return pd.DataFrame(rows).sort_values(["Activity_Score", "Ret_10D"], ascending=False).reset_index(drop=True)


def _prepare_log(log, current_only=True, dedupe=True, gap_days=7):
    lg = log.copy()
    if "signal" in lg.columns:
        lg = lg[lg["signal"].isin(ACC_SIGNALS)]
    lg["run_date"] = pd.to_datetime(lg["run_date"], errors="coerce")
    lg = lg.dropna(subset=["run_date"])
    lg["ver"] = lg["ver"].fillna("v11").astype(str) if "ver" in lg.columns else "v11"
    if current_only:
        lg = lg[lg["ver"] == SCORE_VERSION]
    if dedupe and not lg.empty:
        # one trade per EPISODE: the same stock re-logged on consecutive days is ONE idea, not many samples
        keep = set()
        for sym, g in lg.groupby("symbol"):
            for ep in _episodes(g.run_date, gap_days):
                keep.add((sym, ep[0]))
        lg = lg[[(sy, d) in keep for sy, d in zip(lg.symbol, lg.run_date)]]
    return lg.sort_values("run_date").reset_index(drop=True)


def outcome_dashboard(hist, log=None, nifty=None, current_only=True, dedupe=True):
    """Realistic replay of every logged signal:
      pending -> entry must actually trigger (limit if entry <= signal price, else stop-buy) within the validity
      window, else 'No entry'; gaps fill at the open; split events after the signal rescale the logged levels;
      SL is checked before T1 on the same bar; time-stop after TIME_STOP_SESSIONS; costs and stop slippage deducted.
    status: No entry | Pending | Open | SL | T1 | Time.   T2/T3 are tracked as hit flags (reached before SL)."""
    if log is None:
        log = load_signal_log()
    if hist is None or hist.empty or log is None or log.empty:
        return pd.DataFrame()
    lg = _prepare_log(log, current_only, dedupe)
    if lg.empty:
        return pd.DataFrame()
    h = hist.copy()
    h["Date"] = pd.to_datetime(h["Date"], errors="coerce")
    h = h.dropna(subset=["Date", "Symbol", "LOW_PRICE", "HIGH_PRICE", "CLOSE_PRICE"])
    syms = set(lg.symbol.astype(str))
    grouped = {}
    for sym, g in h[h.Symbol.isin(syms)].groupby("Symbol"):
        g = g.sort_values("Date").reset_index(drop=True)
        ratio = _split_ratio(g) if "PREV_CLOSE" in g.columns else np.ones(len(g))
        opn = g["OPEN_PRICE"].astype(float).values if "OPEN_PRICE" in g.columns else g["CLOSE_PRICE"].astype(float).values
        grouped[sym] = (g["Date"].values.astype("datetime64[ns]"), np.where(np.isfinite(opn), opn, g["CLOSE_PRICE"].astype(float).values),
                        g["HIGH_PRICE"].astype(float).values, g["LOW_PRICE"].astype(float).values,
                        g["CLOSE_PRICE"].astype(float).values, ratio)
    nd = nc = None
    try:
        if nifty is not None and not nifty.empty:
            nd = pd.to_datetime(nifty["Date"]).values.astype("datetime64[ns]"); nc = nifty["Close"].astype(float).values
    except Exception:
        nd = nc = None

    def _bench(dt):
        if nd is None:
            return np.nan
        k = np.searchsorted(nd, np.datetime64(dt), side="right") - 1
        return float(nc[k]) if k >= 0 else np.nan

    rows = []
    for r in lg.itertuples(index=False):
        try:
            sym = str(r.symbol); rd = np.datetime64(pd.Timestamp(r.run_date))
            entry, sl, t1, t2, t3 = (float(getattr(r, k)) for k in ("entry", "sl", "t1", "t2", "t3"))
            price = float(getattr(r, "price", 0) or 0) or entry
            if entry <= 0 or sl <= 0 or sl >= entry or t1 <= entry:
                continue
            if sym not in grouped:
                continue
            D, O, H, L, C, ratio = grouped[sym]
            f = float(np.prod(ratio[D > rd]))                 # splits/bonus after the signal -> rescale levels
            entry, sl, t1, t2, t3, price = (x * f for x in (entry, sl, t1, t2, t3, price))
            n = len(D); i0 = int(np.searchsorted(D, rd, side="right"))
            valid_n = SIGNAL_VALID_SESSIONS
            vu = getattr(r, "valid_until", None)
            if isinstance(vu, str) and vu:
                try:
                    valid_n = max(1, int(np.searchsorted(D, np.datetime64(pd.Timestamp(vu)), side="right")) - i0) \
                        if pd.Timestamp(vu) <= pd.Timestamp(D[-1]) else SIGNAL_VALID_SESSIONS
                except Exception:
                    pass
            base = {"run_date": pd.Timestamp(r.run_date), "symbol": sym, "ver": getattr(r, "ver", "v11"),
                    "status": "Pending", "return_pct": 0.0, "gross_pct": 0.0, "days": 0, "days_tracked": max(0, n - i0),
                    "days_to_fill": np.nan, "fill_px": np.nan, "risk_pct": (entry - sl) / entry * 100,
                    "r_mult": np.nan, "hit_t1": 0, "hit_t2": 0, "hit_t3": 0, "bench_pct": np.nan, "alpha_pct": np.nan}
            if i0 >= n:
                rows.append(base); continue
            mode = "limit" if entry <= price * 1.0005 else "stop"
            fj = None; fill = np.nan; gapped = False
            for j in range(i0, min(n, i0 + valid_n)):
                if mode == "limit" and L[j] <= entry:
                    fill = min(O[j], entry); fj = j; break
                if mode == "stop" and H[j] >= entry:
                    fill = max(O[j], entry)
                    if fill > entry * 1.02:                  # gapped far above the trigger: not a clean fill
                        gapped = True
                        break
                    fj = j; break
            if fj is None:
                base["status"] = "Pending" if n < i0 + valid_n and not gapped else "No entry"
                rows.append(base); continue
            base["days_to_fill"] = fj - i0 + 1; base["fill_px"] = round(fill, 2)
            base["risk_pct"] = (fill - sl) / fill * 100 if fill > sl else np.nan
            ex = None; st_ = "Open"; xj = n - 1
            for j in range(fj, n):
                held = j - fj + 1
                if L[j] <= sl or (j > fj and O[j] <= sl):
                    ex = O[j] if (j > fj and O[j] <= sl) else sl; st_ = "SL"; xj = j; break
                # limit order filled during the day: the day's high may be from BEFORE the fill, so use the close
                top = C[j] if (j == fj and mode == "limit" and O[j] > entry) else H[j]
                if top >= t1 or (j > fj and O[j] >= t1):
                    ex = O[j] if (j > fj and O[j] >= t1) else t1; st_ = "T1"; xj = j; break
                if held >= TIME_STOP_SESSIONS:
                    ex = C[j]; st_ = "Time"; xj = j; break
            if ex is None:
                ex = C[n - 1]
            gross = (ex / fill - 1) * 100
            net = gross - PLAN_COST_PCT - (PLAN_SL_SLIP_PCT if st_ == "SL" else 0.0)
            base.update({"status": st_, "gross_pct": round(gross, 2), "return_pct": round(net, 2),
                         "days": xj - fj + 1})
            if base["risk_pct"] and np.isfinite(base["risk_pct"]) and base["risk_pct"] > 0:
                base["r_mult"] = round(net / base["risk_pct"], 2)
            if st_ == "T1":                                   # did it keep running to T2 / T3 before the stop?
                base["hit_t1"] = 1
                for k in range(xj, min(n, fj + TIME_STOP_SESSIONS)):
                    if k > xj and L[k] <= sl:
                        break
                    top = C[k] if (k == fj and mode == "limit" and O[k] > entry) else H[k]
                    if top >= t2: base["hit_t2"] = 1
                    if top >= t3:
                        base["hit_t3"] = 1; break
            b0, b1 = _bench(D[fj]), _bench(D[xj])
            if np.isfinite(b0) and np.isfinite(b1) and b0 > 0:
                base["bench_pct"] = round((b1 / b0 - 1) * 100, 2)
                base["alpha_pct"] = round(base["return_pct"] - base["bench_pct"], 2)
            rows.append(base)
        except Exception:
            continue
    return pd.DataFrame(rows)


def outcome_summary(od):
    """Honest summary: closed trades and open mark-to-market are reported separately; expectancy is computed
    from win-rate x avg win - loss-rate x avg loss (in % and in R), after costs."""
    out = {"signals": 0}
    if od is None or od.empty:
        return out
    trig = od[od.status.isin(["SL", "T1", "Time", "Open"])]
    closed = trig[trig.status != "Open"]
    opn = trig[trig.status == "Open"]
    out.update({
        "signals": int(len(od)), "no_entry": int((od.status == "No entry").sum()),
        "pending": int((od.status == "Pending").sum()), "triggered": int(len(trig)),
        "closed": int(len(closed)), "open": int(len(opn)),
        "symbols": int(od.symbol.nunique()),
        "t1": int((closed.status == "T1").sum()), "sl": int((closed.status == "SL").sum()),
        "time": int((closed.status == "Time").sum()),
    })
    out["fill_rate"] = round(100 * out["triggered"] / max(1, out["triggered"] + out["no_entry"]), 1)
    if len(closed):
        w = closed[closed.return_pct > 0]; lo = closed[closed.return_pct <= 0]
        wr = len(w) / len(closed)
        aw = float(w.return_pct.mean()) if len(w) else 0.0; al = float(-lo.return_pct.mean()) if len(lo) else 0.0
        out.update({"win_rate_closed": round(wr * 100, 1), "avg_win": round(aw, 2), "avg_loss": round(al, 2),
                    "expectancy_pct": round(wr * aw - (1 - wr) * al, 2),
                    "expectancy_r": round(float(closed.r_mult.mean()), 2) if closed.r_mult.notna().any() else np.nan,
                    "profit_factor": round(float(w.return_pct.sum() / -lo.return_pct.sum()), 2)
                    if len(lo) and lo.return_pct.sum() < 0 else np.nan,
                    "avg_days": round(float(closed.days.mean()), 1)})
        out["t2_of_t1"] = round(100 * closed.hit_t2.sum() / max(1, (closed.status == "T1").sum()), 1)
        out["t3_of_t1"] = round(100 * closed.hit_t3.sum() / max(1, (closed.status == "T1").sum()), 1)
        if closed.alpha_pct.notna().any():
            out["avg_alpha"] = round(float(closed.alpha_pct.mean()), 2)
    if len(opn):
        out["open_mtm_avg"] = round(float(opn.return_pct.mean()), 2)
        out["open_losing"] = int((opn.return_pct < 0).sum())
    if len(trig):       # everything that triggered, open positions marked to market
        out["all_triggered_win_pct"] = round(100 * float((trig.return_pct > 0).mean()), 1)
        out["all_triggered_avg"] = round(float(trig.return_pct.mean()), 2)
    out["sample_ok"] = bool(len(closed) >= 30)
    return out
