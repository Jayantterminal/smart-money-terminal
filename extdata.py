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
    if not (ratios or pros or cons):
        return {}
    return {"ratios": ratios, "pros": [p for p in pros if p], "cons": [c for c in cons if c]}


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


def fetch_tickertape_url(symbol: str) -> str:
    try:
        r = requests.get("https://api.tickertape.in/search", timeout=TIMEOUT,
                         params={"text": symbol, "types": "stock", "pageNumber": 0},
                         headers={"User-Agent": _UA, "Accept": "application/json, text/plain, */*",
                                  "accept-version": "7.9.0", "Referer": "https://www.tickertape.in/"})
        if r.status_code == 200:
            slug = find_tickertape_slug(r.json(), symbol)
            if slug and slug.startswith("/"):
                return "https://www.tickertape.in" + slug
    except Exception:
        pass
    return ""


def tickertape_fallback_url(symbol: str, company: str = "") -> str:
    return "https://www.google.com/search?q=" + quote(f"site:tickertape.in/stocks {company or symbol} {symbol}")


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
