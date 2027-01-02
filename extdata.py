"""
extdata.py - on-demand outside view of ONE stock: Screener.in fundamentals, TradingView technical rating and the
Tickertape page link. Called only when a stock is opened (one request per site, cached by the app for hours).

These sites have no official free API. Screener.in is read from its public company page, TradingView from the same
public scanner endpoint its own widgets call, Tickertape from its public search endpoint. Any of them can change or
refuse a cloud server at any time, so every function returns {} / None on failure and the app then shows just
the link. Parsers are covered by tests against saved samples of the page structure, not against the live sites.
"""
from __future__ import annotations

import html as _html
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pandas as pd
import requests

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/124 Safari/537.36")
TIMEOUT = 9
RATIO_ORDER = ["Market Cap", "Stock P/E", "ROCE", "ROE", "Book Value", "Dividend Yield", "High / Low", "Face Value"]


def _text(fragment: str) -> str:
    t = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", _html.unescape(t)).strip()


# ------------------------------------------------------------------ Screener.in
def parse_screener(page: str) -> dict:
    """{'ratios': [(name, value)], 'pros': [...], 'cons': [...]} from a Screener company page ({} if nothing found)."""
    ratios = []
    m = re.search(r'id="top-ratios"(.*?)</ul>', page or "", re.S)
    if m:
        for li in re.findall(r"<li[^>]*>(.*?)</li>", m.group(1), re.S):
            nm = re.search(r'class="name"[^>]*>(.*?)</span>', li, re.S)
            if not nm:
                continue
            name = _text(nm.group(1))
            value = _text(li[nm.end():])
            if name and value:
                ratios.append((name, value))
    if not ratios:                                   # fallback: plain-text patterns
        flat = _text(page or "")
        for name in RATIO_ORDER:
            mm = re.search(re.escape(name) + r"\s+(₹?\s*[\d,\.]+(?:\s*/\s*[\d,\.]+)?\s*(?:Cr\.|%)?)", flat)
            if mm:
                ratios.append((name, mm.group(1).strip()))

    def bullets(cls):
        mm = re.search(r'class="%s"[^>]*>(.*?)</ul>' % cls, page or "", re.S)
        return [_text(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", mm.group(1), re.S)] if mm else []

    pros, cons = bullets("pros"), bullets("cons")
    ab = (re.search(r'<div[^>]*class="[^"]*\babout\b[^"]*"[^>]*>(.*?)</div>', page or "", re.S)
          or re.search(r'class="company-profile".*?<p[^>]*>(.*?)</p>', page or "", re.S))
    about = _text(ab.group(1)) if ab else ""
    if not (ratios or pros or cons or about):
        return {}
    return {"ratios": ratios, "pros": [p for p in pros if p], "cons": [c for c in cons if c], "about": about}


def fetch_screener(symbol: str) -> dict:
    for path in (f"{quote(symbol, safe='')}/consolidated/", f"{quote(symbol, safe='')}/"):
        url = f"https://www.screener.in/company/{path}"
        try:
            r = requests.get(url, headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            out = parse_screener(r.text)
            if out and out.get("ratios"):
                out["url"] = url
                out["basis"] = "consolidated" if "consolidated" in path else "standalone"
                return out
        except Exception:
            continue
    return {}


# ------------------------------------------------------------------ TradingView
TV_COLUMNS = ["Recommend.All", "Recommend.MA", "Recommend.Other", "RSI", "ADX", "SMA50", "SMA200", "close",
              "price_earnings_ttm", "market_cap_basic"]


def rating_label(score) -> str:
    try:
        x = float(score)
    except (TypeError, ValueError):
        return "-"
    if x >= 0.5: return "Strong buy"
    if x >= 0.1: return "Buy"
    if x > -0.1: return "Neutral"
    if x > -0.5: return "Sell"
    return "Strong sell"


def parse_tradingview(js: dict) -> dict:
    try:
        row = js["data"][0]["d"]
    except Exception:
        return {}
    d = dict(zip(TV_COLUMNS, row))
    if d.get("Recommend.All") is None:
        return {}
    out = {"rating": rating_label(d["Recommend.All"]), "score": d["Recommend.All"],
           "ma_rating": rating_label(d.get("Recommend.MA")), "osc_rating": rating_label(d.get("Recommend.Other")),
           "rsi": d.get("RSI"), "adx": d.get("ADX"), "sma50": d.get("SMA50"), "sma200": d.get("SMA200"),
           "close": d.get("close"), "pe": d.get("price_earnings_ttm"), "mcap": d.get("market_cap_basic")}
    return out


def fetch_tradingview(symbol: str) -> dict:
    try:
        r = requests.post("https://scanner.tradingview.com/india/scan", timeout=TIMEOUT,
                          headers={"User-Agent": _UA, "Content-Type": "application/json"},
                          json={"symbols": {"tickers": [f"NSE:{symbol}"]}, "columns": TV_COLUMNS})
        return parse_tradingview(r.json()) if r.status_code == 200 else {}
    except Exception:
        return {}


# ------------------------------------------------------------------ Market cap (all NSE stocks at once)
MCAP_PAGE = 1000


def parse_tv_mcaps(js: dict) -> dict:
    """{NSE symbol: market cap in Rs Cr} from one page of TradingView scanner output (columns: name, market_cap_basic)."""
    out = {}
    try:
        for row in js["data"]:
            name, cap = row["d"][0], row["d"][1]
            if name and cap is not None and float(cap) > 0:
                out[str(name).upper()] = round(float(cap) / 1e7, 2)       # rupees -> crore
    except Exception:
        return {}
    return out


def fetch_market_caps(max_pages: int = 8) -> dict:
    """Market cap (Rs Cr) for every NSE stock, from the same public TradingView scanner the single-stock lookup uses.
    One request returns up to MCAP_PAGE stocks, so 3-4 requests cover the market. Returns {} on any failure."""
    out: dict = {}
    for page in range(max_pages):
        body = {"filter": [{"left": "exchange", "operation": "equal", "right": "NSE"}],
                "options": {"lang": "en"}, "markets": ["india"],
                "symbol": {"query": {"types": ["stock"]}, "tickers": []},
                "columns": ["name", "market_cap_basic"],
                "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"},
                "range": [page * MCAP_PAGE, (page + 1) * MCAP_PAGE]}
        try:
            r = requests.post("https://scanner.tradingview.com/india/scan", timeout=TIMEOUT * 2,
                              headers={"User-Agent": _UA, "Content-Type": "application/json"}, json=body)
            if r.status_code != 200:
                break
            got = parse_tv_mcaps(r.json())
        except Exception:
            break
        if not got:
            break
        out.update(got)
        if len(got) < MCAP_PAGE * 0.5 and page > 0:            # a short page = the end of the list
            break
    return out


# ------------------------------------------------------------------ Sector for stocks NSE's index lists do not cover
# TradingView's coarse sector -> the NSE-style sector names this app (and the NSDL sector report) use.
TV_SECTOR_TO_NSE = {
    "Finance": "Financial Services", "Technology Services": "Information Technology",
    "Electronic Technology": "Capital Goods", "Health Technology": "Healthcare", "Health Services": "Healthcare",
    "Process Industries": "Chemicals", "Producer Manufacturing": "Capital Goods",
    "Consumer Non-Durables": "Fast Moving Consumer Goods", "Consumer Durables": "Consumer Durables",
    "Consumer Services": "Consumer Services", "Retail Trade": "Consumer Services",
    "Distribution Services": "Services", "Commercial Services": "Services", "Transportation": "Services",
    "Communications": "Telecommunication", "Energy Minerals": "Oil, Gas & Consumable Fuels",
    "Non-Energy Minerals": "Metals & Mining", "Industrial Services": "Construction", "Utilities": "Power",
}
SECTOR_EXTRA_CSV = "sector_extra.csv"


def parse_tv_sectors(js: dict) -> dict:
    """{NSE symbol: NSE-style sector} from one scanner page (columns: name, sector). Unknown / odd sectors are skipped."""
    out = {}
    try:
        for row in js["data"]:
            name, sec = row["d"][0], row["d"][1]
            mapped = TV_SECTOR_TO_NSE.get(str(sec))
            if name and mapped:
                out[str(name).upper()] = mapped
    except Exception:
        return {}
    return out


def fetch_tv_sectors(max_pages: int = 8) -> dict:
    out: dict = {}
    for page in range(max_pages):
        body = {"filter": [{"left": "exchange", "operation": "equal", "right": "NSE"}],
                "options": {"lang": "en"}, "markets": ["india"],
                "symbol": {"query": {"types": ["stock"]}, "tickers": []},
                "columns": ["name", "sector"],
                "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"},
                "range": [page * MCAP_PAGE, (page + 1) * MCAP_PAGE]}
        try:
            r = requests.post("https://scanner.tradingview.com/india/scan", timeout=TIMEOUT * 2,
                              headers={"User-Agent": _UA, "Content-Type": "application/json"}, json=body)
            if r.status_code != 200:
                break
            got = parse_tv_sectors(r.json())
        except Exception:
            break
        if not got:
            break
        out.update(got)
    return out


def refresh_sector_extra(data_dir: str) -> int:
    """Daily job: store TradingView sectors in data/sector_extra.csv (used ONLY for stocks the NSE lists do not cover).
    A failed or tiny download keeps the old file. Returns rows stored."""
    got = fetch_tv_sectors()
    if len(got) < 300:
        return 0
    import os
    os.makedirs(data_dir, exist_ok=True)
    pd.DataFrame({"Symbol": list(got), "Sector": list(got.values())}).to_csv(os.path.join(data_dir, SECTOR_EXTRA_CSV), index=False)
    return len(got)


def add_market_cap(df, caps: dict | None = None, sym_col: str = "Symbol"):
    """Adds 'MCap_Cr' (NaN where unknown). Never raises: on any problem the frame comes back unchanged."""
    try:
        if df is None or df.empty or sym_col not in df.columns:
            return df
        caps = fetch_market_caps() if caps is None else caps
        if not caps:
            return df
        out = df.copy()
        out["MCap_Cr"] = out[sym_col].astype(str).str.upper().map(caps)
        out.attrs = dict(getattr(df, "attrs", {}))
        return out
    except Exception:
        return df


# ------------------------------------------------------------------ Fundamentals (all NSE stocks at once)
FUND_CSV = "fundamentals.csv"
FUND_FIELDS = {                     # our column: (TradingView field, divisor)
    "MCap_Cr": ("market_cap_basic", 1e7), "PE": ("price_earnings_ttm", 1), "PB": ("price_book_fq", 1),
    "EPS": ("earnings_per_share_diluted_ttm", 1), "Payout_Pct": ("dividend_payout_ratio_ttm", 1),
    "Profit_Cr": ("net_income_ttm", 1e7), "Debt_Cr": ("total_debt_fq", 1e7), "Assets_Cr": ("total_assets_fq", 1e7),
    "Cash_Cr": ("cash_n_short_term_invest_fq", 1e7), "Float_Sh": ("float_shares_outstanding", 1),
    "Total_Sh": ("total_shares_outstanding", 1),
}


FUND_EXTRA = {
    "ROE": ("return_on_equity", 1), "ROA": ("return_on_assets", 1), "ROIC": ("return_on_invested_capital", 1),
    "Debt_Equity": ("debt_to_equity", 1), "Current_Ratio": ("current_ratio", 1),
    "Div_Yield": ("dividends_yield_current", 1), "Sales_Cr": ("total_revenue_ttm", 1e7),
    "Sales_Growth": ("total_revenue_yoy_growth_ttm", 1), "Net_Margin": ("after_tax_margin", 1),
    "Op_Margin": ("operating_margin", 1), "EPS_Growth": ("earnings_per_share_diluted_yoy_growth_ttm", 1),
    "PS": ("price_revenue_ttm", 1), "EV_EBITDA": ("enterprise_value_ebitda_ttm", 1),
}


def sym_key(s) -> str:
    """M&M / M_M and BAJAJ-AUTO / BAJAJ_AUTO are the same stock: compare letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def parse_tv_fundamentals(js: dict, fields: dict = FUND_FIELDS) -> list:
    rows = []
    try:
        for row in js["data"]:
            vals = row["d"]
            if not vals or not vals[0]:
                continue
            rec = {"Key": sym_key(vals[0])}
            for (col, (_f, div)), v in zip(fields.items(), vals[1:]):
                rec[col] = None if v is None else round(float(v) / div, 4)
            rows.append(rec)
    except Exception:
        return []
    return rows


def _scan_all(fields: dict, max_pages: int) -> list:
    rows = []
    for page in range(max_pages):
        body = {"filter": [{"left": "exchange", "operation": "equal", "right": "NSE"}],
                "options": {"lang": "en"}, "markets": ["india"],
                "symbol": {"query": {"types": ["stock"]}, "tickers": []},
                "columns": ["name"] + [f for f, _d in fields.values()],
                "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"},
                "range": [page * MCAP_PAGE, (page + 1) * MCAP_PAGE]}
        try:
            r = requests.post("https://scanner.tradingview.com/india/scan", timeout=TIMEOUT * 2,
                              headers={"User-Agent": _UA, "Content-Type": "application/json"}, json=body)
            if r.status_code != 200:
                print("Fundamentals: source answered", r.status_code, r.text[:200])
                break
            got = parse_tv_fundamentals(r.json(), fields)
        except Exception:
            break
        if not got:
            break
        rows += got
        if len(got) < MCAP_PAGE:
            break
    return rows


def fetch_fundamentals(max_pages: int = 8) -> pd.DataFrame:
    """One row per NSE stock. Empty frame on any failure. Insider_Pct = shares that are not free float
    (close to promoter holding, but not the exchange's promoter figure)."""
    rows = _scan_all(FUND_FIELDS, max_pages)
    if not rows:
        return pd.DataFrame()
    d = pd.DataFrame(rows).drop_duplicates("Key")
    extra = _scan_all(FUND_EXTRA, max_pages)
    if extra:
        d = d.merge(pd.DataFrame(extra).drop_duplicates("Key"), on="Key", how="left")
    num = d.drop(columns="Key").apply(pd.to_numeric, errors="coerce")
    d = pd.concat([d[["Key"]], num], axis=1)
    d["Insider_Pct"] = ((1 - d.Float_Sh / d.Total_Sh.where(d.Total_Sh > 0)) * 100).clip(0, 100).round(1)
    d["Debt_Assets"] = (d.Debt_Cr / d.Assets_Cr.where(d.Assets_Cr > 0)).round(3)
    d["Div_Cover"] = (100 / d.Payout_Pct.where(d.Payout_Pct > 0)).round(1)
    return d.drop(columns=["Float_Sh", "Total_Sh", "Assets_Cr"])


def refresh_fundamentals(data_dir: str) -> int:
    """Daily job: store them in data/fundamentals.csv. A failed or tiny download keeps the old file."""
    d = fetch_fundamentals()
    if len(d) < 300:
        return 0
    import os
    os.makedirs(data_dir, exist_ok=True)
    d.to_csv(os.path.join(data_dir, FUND_CSV), index=False)
    return len(d)


# ------------------------------------------------------------------ Tickertape
def find_tickertape_slug(payload, symbol: str):
    """Walks any JSON shape and returns the 'slug' of the item whose 'ticker' equals the NSE symbol."""
    stack = [payload]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            if str(x.get("ticker", "")).upper() == symbol.upper() and x.get("slug"):
                return str(x["slug"])
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)
    return None


def _tickertape_search(text: str, symbol: str) -> str:
    r = requests.get("https://api.tickertape.in/search", timeout=TIMEOUT,
                     params={"text": text, "types": "stock", "pageNumber": 0},
                     headers={"User-Agent": _UA, "Accept": "application/json, text/plain, */*",
                              "accept-version": "7.9.0", "Referer": "https://www.tickertape.in/",
                              "Origin": "https://www.tickertape.in"})
    if r.status_code != 200:
        return ""
    slug = find_tickertape_slug(r.json(), symbol)
    return "https://www.tickertape.in" + slug if slug and slug.startswith("/") else ""


def fetch_tickertape_url(symbol: str) -> str:
    """Direct Tickertape stock page, or '' when the lookup fails. Tries the symbol as typed and, for symbols with
    '&' / '-', the plain-letters form (Tickertape's own search normalises those)."""
    tries = [symbol]
    plain = re.sub(r"[^A-Za-z0-9]", "", symbol)
    if plain and plain != symbol:
        tries.append(plain)
    for text in tries:
        for _attempt in range(2):                     # one retry: the endpoint is flaky from cloud servers
            try:
                url = _tickertape_search(text, symbol)
                if url:
                    return url
                break                                  # answered, but no match: a retry will not help
            except Exception:
                continue
    return ""


def tickertape_fallback_url(symbol: str, company: str = "") -> str:
    """Used only when the lookup above failed. DuckDuckGo's leading backslash means 'go straight to the first
    result', so the button lands on the Tickertape page itself and not on a list of search results."""
    return "https://duckduckgo.com/?q=" + quote(f"\\site:tickertape.in/stocks {company or symbol} {symbol}")


# ------------------------------------------------------------------ all at once
def fetch_all(symbol: str) -> dict:
    """Runs the three lookups in parallel. Raises RuntimeError if every one of them failed (so the app does not cache
    an all-empty answer for hours)."""
    with ThreadPoolExecutor(max_workers=3) as ex:
        f1, f2, f3 = ex.submit(fetch_screener, symbol), ex.submit(fetch_tradingview, symbol), ex.submit(fetch_tickertape_url, symbol)
        out = {"screener": f1.result(), "tradingview": f2.result(), "tickertape_url": f3.result()}
    if not any(out.values()):
        raise RuntimeError("no outside data reachable")
    return out
