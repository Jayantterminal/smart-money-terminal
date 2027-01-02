"""
app.py - Smart Money Terminal (v28)

Design rules
  * no sidebar, no filter forms: every screen is a ready list, one tap away
  * one fixed, readable table per list (9-10 columns); everything else lives in the stock detail
  * the full data of a stock is one expander away, never mixed into the first view
  * read-only app: only daily_job.py writes the signal log
  * v18: the app READS the daily job's snapshot (data/snapshot/*) instead of downloading NSE data itself;
         it falls back to a live NSE download only if no usable snapshot exists
  * v20: readable callouts (own HTML boxes instead of Streamlit's alert widgets), larger / darker chart text,
         direct Tickertape link, 1M return + market cap in the momentum tables, sector rotation from an uploaded
         NSE fortnightly Excel (fortnightly.py)
  * v21: the NSDL FPI fortnightly sector-wise report is read directly (4 blocks, INR half), flows scaled by AUC;
         "Save to history" crash fixed; 10-day table is split-adjusted; market cap lookup backs off when down
"""
import html
import base64
import os
import time

import numpy as np
import requests
import pandas as pd
from datetime import date, datetime
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import engine as E
import alt_data as A
import extdata as X
import news as NW
import custom_screens as CS
import footprint as FP
import fortnightly as FN
import market as M
import nse_holidays as H
import snapshot as S
import ui_theme as U_THEME
import ui_utils as U
from version import __version__, DISCLAIMER

# Backup for a wrong / missing .streamlit/config.toml (e.g. the file was uploaded to the repo root, where Streamlit
# ignores it): apply the light theme in code. It takes effect for the next browser session at the latest.
try:
    from streamlit import config as _cfg
    if _cfg.get_option("theme.base") != "light" or _cfg.get_option("theme.textColor") not in ("#000000", "#000"):
        for _k, _v in {"theme.base": "light", "theme.primaryColor": "#f97316", "theme.backgroundColor": "#ffffff",
                       "theme.secondaryBackgroundColor": "#fff1e0", "theme.textColor": "#000000", "theme.baseFontSize": 17,
                       "theme.dataframeHeaderBackgroundColor": "#fed7aa", "theme.dataframeHeaderTextColor": "#000000",
                       "theme.dataframeBorderColor": "#fdba74"}.items():
            _cfg.set_option(_k, _v)
except Exception:
    pass

st.set_page_config(page_title="Smart Money Terminal", page_icon=(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")
                              if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")) else "📈"), layout="wide",
                   initial_sidebar_state="collapsed")


# Own HTML callouts instead of st.warning / st.info: Streamlit's alert widgets take their background from the
# browser theme (they turned black with black text on some browsers). These have a fixed light background.
def _callout(msg, kind):
    st.markdown(f'<div class="co {kind}">{html.escape(str(msg))}</div>', unsafe_allow_html=True)


def c_note(msg): _callout(msg, "note")
def c_warn(msg): _callout(msg, "warn")
def c_ok(msg): _callout(msg, "ok")
def c_bad(msg): _callout(msg, "bad")


def _secret(name):
    v = os.environ.get(name, "")
    if not v:
        try:
            v = str(st.secrets.get(name, ""))
        except Exception:
            v = ""
    return v


# Streamlit's dark theme turns every table black (tables are drawn on a canvas and ignore our CSS).
def _reset_saved_theme():
    """A browser that once chose Dark/Light in Settings keeps that choice and ignores config.toml. Tables (drawn on a
    canvas) and dialogs then follow the stale dark choice. Forget any saved choice once per browser session, then reload
    so the light theme from config.toml applies."""
    try:
        import streamlit.components.v1 as components
        components.html("""<script>
        try {
          var p = window.parent, ls = p.localStorage, hit = false;
          if (!p.sessionStorage.getItem("smt_theme_reset")) {
            for (var i = ls.length - 1; i >= 0; i--) {
              var k = ls.key(i);
              if (k && k.indexOf("stActiveTheme") === 0) {
                var v = ls.getItem(k) || "";
                if (v.toLowerCase().indexOf("light") === -1 && v.indexOf("Custom") === -1) { ls.removeItem(k); hit = true; }
              }
            }
            p.sessionStorage.setItem("smt_theme_reset", "1");
            if (hit) { p.location.reload(); }
          }
        } catch (e) {}
        </script>""", height=0)
    except Exception:
        pass


_reset_saved_theme()
try:
    if st.context.theme.type == "dark":
        c_warn("Dark theme detected. This app is designed for the light theme: open the top-right menu "
                   "(three dots) -> Settings -> Theme -> Light. (Tables look black otherwise.)")
except Exception:
    pass

# --------------------------------------------------------------------------- style
U_THEME.apply_theme()

MIN_TURNOVER_CR = 5.0   # engine-level liquidity filter (same as daily_job.py)


def esc(x):
    return html.escape(str(x))


def chips(items):
    """items: (label, value, sub, cls). One responsive grid (2 per row on a phone)."""
    out = []
    for it in items:
        lab, val, sub, cls = (list(it) + ["", ""])[:4]
        out.append(f'<div class="chip"><div class="l">{esc(lab)}</div>'
                   f'<div class="v {cls}">{esc(val)}</div><div class="d">{esc(sub)}</div></div>')
    st.markdown('<div class="chips">' + "".join(out) + "</div>", unsafe_allow_html=True)


def style_fig(fig, title_size=17):
    """Black, larger chart text on every chart. Used together with st.plotly_chart(theme=None): Streamlit's own plotly
    theme otherwise overrides the title / axis colours with faint grey on some browsers."""
    ax = dict(tickfont=dict(color="#000000", size=13), title_font=dict(color="#000000", size=14),
              gridcolor="#e5e7eb", linecolor="#6b7280")
    fig.update_layout(template="plotly_white", font=dict(color="#000000", size=14),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      title_font=dict(color="#000000", size=title_size))
    fig.update_xaxes(**ax)
    fig.update_yaxes(**ax)
    fig.update_annotations(font=dict(color="#000000", size=14))
    return fig


# --------------------------------------------------------------------------- data
MOM_MIN_PRICE = 100.0            # the 10D momentum screens only look at stocks priced >= this ...
MOM_MIN_TURNOVER_CR = 10.0       # ... and with 10-day average turnover >= this (Rs Cr / day)
EMPTY_LOAD = dict(hist=pd.DataFrame(), scr=pd.DataFrame(), info={}, fetched="-", deals=pd.DataFrame(), fiidii=None,
                  insider=pd.DataFrame(), breadth={}, nifty_snap={}, outcomes=pd.DataFrame(), stats={},
                  bh10=pd.DataFrame(), nifty=pd.DataFrame(columns=["Date", "Close"]), source="none", meta={})


@st.cache_data(ttl=3600, show_spinner=False)
def nifty_daily():
    try:
        return M.fetch_index("^NSEI", "2y")
    except Exception:
        return pd.DataFrame(columns=["Date", "Close"])


@st.cache_data(ttl=3600, show_spinner=False)
def get_outcome_table(asof_s, current_only, _hist, _nifty):
    nf = _nifty if _nifty is not None and not _nifty.empty else None
    return E.outcome_dashboard(_hist, nifty=nf, current_only=current_only)


@st.cache_data(show_spinner="Loading daily snapshot...")
def load_from_snapshot(snap_mtime, log_mtime):
    """Fast path: read the files written by daily_job.py. The two arguments only exist to change the cache key
    (names must NOT start with an underscore, or Streamlit would leave them out of the key)."""
    snap = S.load_snapshot(E.DATA_DIR)
    if snap is None:
        return None
    meta, scr, hist = snap["meta"], snap["scr"], snap["hist"]
    try:
        outcomes = E.signal_outcomes(hist)
    except Exception:
        outcomes = pd.DataFrame()
    return dict(hist=hist, scr=scr, info=dict(meta.get("info", {})), fetched=str(meta.get("run_at_ist", "-")),
                deals=snap["deals"], fiidii=meta.get("fiidii"), insider=snap["insider"],
                breadth=dict(meta.get("breadth") or {}), nifty_snap=dict(meta.get("nifty_snap") or {}),
                outcomes=outcomes, stats=dict(meta.get("stats", {})), bh10=snap["bh10"], nifty=snap["nifty"],
                source="snapshot", meta=meta)


@st.cache_data(ttl=1800, show_spinner="No daily snapshot found - loading live NSE data (about 15 sec)...")
def load_live():
    """Slow fallback (the old behaviour): download 65 days from NSE and compute here."""
    hist, info = E.fetch_history(65)
    out = dict(EMPTY_LOAD, hist=hist, info=info, fetched=f"{E.now_ist():%Y-%m-%d %H:%M}", source="live")
    if hist.empty:
        return out
    asof = pd.Timestamp(hist.Date.max())
    nifty_df = M.fill_from_nse(nifty_daily(), hist.Date.unique())
    out["nifty"] = nifty_df
    out["nifty_snap"] = M.snapshot(nifty_df[nifty_df["Date"] <= asof] if not nifty_df.empty else nifty_df)
    sector_map = E.fetch_sector_map()
    scr = E.compute_screener(hist, (), MIN_TURNOVER_CR, sector_map)
    out["bh10"] = E.compute_10d_bhavcopy(hist, sector_map)
    if scr.empty:
        return out
    try: out["deals"] = A.fetch_bulk_block_deals()
    except Exception: pass
    try: scr = A.enrich_screener(scr, hist, out["deals"], nifty_df)
    except Exception: pass
    ls = E.load_long_stats()
    try: scr = E.merge_long_stats(scr, ls)
    except Exception: pass
    out["stats"] = dict(scr.attrs.get("stats", {}))
    try: out["fiidii"] = A.fetch_fiidii()
    except Exception: pass
    try: out["insider"] = A.fetch_insider_trades(days_back=7)
    except Exception: pass
    try: out["breadth"] = E.market_breadth(hist, scr, nifty_df, ls)
    except Exception: pass
    try:
        out["outcomes"] = E.signal_outcomes(hist)
        scr = E.reentry_stats(scr, asof, out["outcomes"])       # read-only: only daily_job.py writes the log
    except Exception:
        scr["Reentry"] = "First time"
        scr["Appearances_120D"] = 1
        scr["Days_Since_First"] = 0
    out["scr"] = E.add_company(scr)
    return out


def _log_mtime():
    try:
        return os.path.getmtime(E.SIGNALS_CSV)
    except OSError:
        return 0.0


def load():
    if os.environ.get("SMT_LIVE") != "1":
        d = load_from_snapshot(S.meta_mtime(E.DATA_DIR), _log_mtime())
        if d is not None:
            return d
    return load_live()


D = load()
hist, scr, info, fetched = D["hist"], D["scr"], D["info"], D["fetched"]
deals, fiidii, insider, breadth = D["deals"], D["fiidii"], D["insider"], D["breadth"]
nifty_snap, outcomes, stats, bh10, nifty_df, META = D["nifty_snap"], D["outcomes"], D["stats"], D["bh10"], D["nifty"], D["meta"]


@st.cache_data(ttl=1800, show_spinner="Loading indices...")
def _index_history():
    c = M.fetch_index_closes([x[1] for x in M.INDEXES])
    if c.empty:
        raise RuntimeError("no index data")          # an empty answer is never cached
    return c


@st.cache_data(ttl=60, show_spinner=False)
def _index_live():
    c = M.live_closes([x[1] for x in M.INDEXES])
    if c.empty:
        raise RuntimeError("no live data")
    return c


@st.cache_data(ttl=60, show_spinner=False)
def index_closes():
    """2 years of closes with the latest price on top (refreshed every minute)."""
    try:
        hist_c = _index_history()
    except Exception:
        hist_c = pd.DataFrame()
    try:
        live = _index_live()
    except Exception:
        live = pd.DataFrame()
    return M.overlay(hist_c, live)


NIFTY_SAVED = nifty_df          # what the daily job stored (official NSE closes); never overwritten below


def current_nifty():
    """(series, summary) of the Nifty: live where possible, else what the daily job saved."""
    try:
        c = index_closes()
        series = pd.DataFrame(columns=["Date", "Close"])
        if "^NSEI" in c.columns:
            s_ = c["^NSEI"].dropna()
            series = pd.DataFrame({"Date": s_.index, "Close": s_.values})
        if not NIFTY_SAVED.empty:
            saved = NIFTY_SAVED[["Date", "Close"]].assign(Date=pd.to_datetime(NIFTY_SAVED["Date"]))
            # market open: Yahoo's fresh price wins. Closed: the saved official close wins over Yahoo.
            order = [saved, series] if M.market_open() else [series, saved]
            series = (pd.concat(order).drop_duplicates("Date", keep="last")
                      .sort_values("Date").reset_index(drop=True))
        snap_ = M.snapshot(series)
        if snap_:
            return series, snap_
    except Exception:
        pass
    return nifty_df, nifty_snap


nifty_df, nifty_snap = current_nifty()
if hist.empty or scr.empty:
    st.error("NSE data could not be loaded. NSE may be blocking this server "
             f"(errors: {info.get('errors', '-')}). Try again in a few minutes.")
    if st.button("Retry"):
        st.cache_data.clear()
        st.rerun()
    st.stop()
if "Ret_3M" not in scr.columns:
    st.cache_data.clear()
    st.error("engine.py is an older version. Upload the matching files.")
    st.stop()

asof = pd.Timestamp(hist.Date.max())
ALL_SYMS = sorted(scr.Symbol.tolist())
pool = scr                                  # one universe: all liquid NSE stocks (>= 5 Cr/day)
DEALS_STALE = bool(stats.get("deals_stale", False))
DEALS_DATE = stats.get("deals_date")
ACC = ["Strong Accumulation", "Accumulation"]
NIFTY_DAY = pd.Timestamp(nifty_snap["asof"]) if nifty_snap.get("asof") else None
NIFTY_STALE = NIFTY_DAY is not None and NIFTY_DAY.normalize() < asof.normalize()
FRESH = list(E.FRESH_SET)
COMPANY = dict(zip(scr.Symbol, scr["Company"])) if "Company" in scr.columns else {}


def _priority(r):
    if bool(r.get("Wide_Range", False)) or str(r.get("Entry_Status", "")) == "Above zone (wait)":
        return "Watch / extended"
    if str(r.get("Signal", "")) == "Strong Accumulation" and str(r.get("Buying_Status", "")) == "Continuing":
        return "High priority"
    if str(r.get("Signal", "")) == "Accumulation":
        return "Research"
    if str(r.get("Signal", "")) == "Distribution":
        return "Avoid"
    return "Watch"


scr["Priority"] = scr.apply(_priority, axis=1)
PRIO_HELP = {"Watch / extended": "Signal is fine but price already ran (or the 30-day range is very wide): wait for a pullback.",
             "High priority": "Strong Accumulation and buying is continuing.",
             "Research": "Accumulation signal - study it before acting.",
             "Avoid": "Net selling by delivery.", "Watch": "No clear signal yet."}

# --------------------------------------------------------------------------- header + one compact bar
try:
    _age = (pd.Timestamp(E.now_ist()).tz_localize(None).normalize() - pd.Timestamp(asof).normalize()).days
except Exception:
    _age = 0
_healthy = info.get("errors", 0) <= 2 and float(info.get("delivery_cov", 0) or 0) >= 85 and _age <= 4 and not NIFTY_STALE

h1, h2 = st.columns([8, 1], vertical_alignment="center")
with h1:
    _src = "daily job" if D["source"] == "snapshot" else "live NSE download"
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png"), "rb") as fh_:
            _logo = f'<img src="data:image/png;base64,{base64.b64encode(fh_.read()).decode()}" alt="" style="height:104px;width:auto">'
    except OSError:
        _logo = ""
    st.markdown(f'<div class="topbar" style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">{_logo}'
                f'<div class="brand" style="font-size:2.9rem;line-height:1.1;color:#1f2a37">Smart <b style="color:#d4941f">Money</b></div>'
                f'<div class="meta">Data as of {asof:%d %b %Y} (end of day) · {_src}: {esc(fetched)} IST</div></div>',
                unsafe_allow_html=True)
with h2:
    if st.button("Reload", use_container_width=True, help="Re-read the latest daily snapshot"):
        st.cache_data.clear()
        st.rerun()


def _search_cb():
    v = st.session_state.get("search_box")
    if v:
        st.session_state["_pending"] = v
        st.session_state["stock_sel"] = v
        st.session_state["search_box"] = None


# search | navigation | page-specific controls (category pills / "All screens" / market view) - one line
bar_nav, bar_search, bar_up = st.columns([5, 4, 1], vertical_alignment="center")
with bar_nav:
    nav = st.segmented_control("Navigation", ["Screens", "Sectors", "Stock", "Market", "News"], default="Screens",
                               key="nav", label_visibility="collapsed") or "Screens"
with bar_search:
    if nav != "Screens":
        st.selectbox("Search", ALL_SYMS, index=None, placeholder="Search a stock (e.g. TCS)", key="search_box",
                     on_change=_search_cb, label_visibility="collapsed",
                     format_func=lambda s_: f"{s_} - {COMPANY[s_]}" if COMPANY.get(s_) and COMPANY[s_] != s_ else s_)
bar_extra = st.container()

regime = stats.get("regime", "-")       # the regime the signals were actually built with
with bar_up:
    _, _ic = st.columns([1, 1])
    up_slot = _ic.container()
msg_slot = st.container()

@st.fragment(run_every=60)
def _header_cards():
    _b_eng = stats.get("breadth50")
    chip_items = [("Market regime", regime,
                   f"{_b_eng:.0f}% of liquid stocks above 50 DMA" if _b_eng is not None else "Used by the signal engine",
                   "g" if regime == "Bullish" else "r" if regime == "Bearish" else "y")]
    _, ns = current_nifty()
    if ns:
        chip_items.append((f"Nifty 50 ({pd.Timestamp(ns['asof']):%d %b})", f"{ns['price']:,.0f}",
                           f"{ns.get('chg_1d', 0):+.2f}% that day", "g" if ns.get("chg_1d", 0) >= 0 else "r"))
    if breadth:
        b20 = breadth.get("breadth_pct_20", 0) or 0
        chip_items.append(("Above 20 DMA", f"{b20:.0f}%", "short-term breadth, same liquid stocks",
                           "g" if b20 >= 55 else "r" if b20 < 40 else "y"))
    chip_items.append(("Data", "Healthy" if _healthy else "Check",
                       f"{info.get('days', 0)} sessions · delivery {info.get('delivery_cov', 0)}%",
                       "g" if _healthy else "r"))
    chips(chip_items)


_header_cards()

_notes = []
if NIFTY_STALE:
    _notes.append(f"Nifty data is only up to {NIFTY_DAY:%d %b %Y}, stock data is up to {asof:%d %b %Y}. "
                  "Nifty figures are old until the next daily run.")
if D["source"] == "live":
    _notes.append("No daily snapshot found, so this page downloaded NSE data itself (slow, and NSE may block "
                  "cloud servers). Run daily_job.py / the GitHub Action once and commit data/snapshot/.")
else:
    _sage = S.snapshot_age_days(META)
    if _sage is not None and _sage > 4:
        _notes.append(f"Snapshot is {_sage} days old - the daily job may be failing. Check the GitHub Action.")
    try:
        _ran = pd.Timestamp(str(META.get("run_at_ist"))).normalize()
        if _ran > pd.Timestamp(asof).normalize() and \
                pd.Timestamp(str(META.get("run_at_ist"))).hour < 6:
            _notes.append("The daily job ran after midnight IST, so the Telegram alert arrives the next morning. "
                          "Move the cron earlier (see README: Scheduling).")
    except Exception:
        pass
if META.get("holiday_warning") or D["source"] == "live":
    _hw = META.get("holiday_warning") or H.coverage_warning(asof)
    if _hw:
        _notes.append(_hw)
if info.get("errors"):
    _notes.append(f"{info['errors']} day(s) of NSE data failed to download - refresh to retry.")
if info.get("days", 0) < 40:
    _notes.append(f"Only {info['days']} sessions loaded - 3-month comparisons are weak.")
if META.get("deals_failed"):
    _notes.append("Bulk/block deals could not be downloaded in the last run, so deal figures are missing.")
if DEALS_STALE:
    _notes.append(f"Bulk/block deals are not today's (last: {DEALS_DATE}).")
try:
    if scr.Deliv_Per_1M.gt(100).any():
        _notes.append(f"{int(scr.Deliv_Per_1M.gt(100).sum())} stocks show delivery above 100% - source looks suspicious.")
    if "Has_Split_Adjust" in scr.columns and 0 < int(scr.Has_Split_Adjust.sum()) < 200:
        _notes.append(f"{int(scr.Has_Split_Adjust.sum())} stocks had a recent split/bonus (auto-adjusted).")
    _unk = int((scr.Sector.astype(str) == "Unknown").sum())
    if _unk:
        _notes.append(f"{_unk} stocks have no sector (not in the NSE index lists); they are left out of sector rotation.")
except Exception:
    pass
_n_excl = int(stats.get("excluded_non_eq", 0)) if isinstance(stats, dict) else 0
if _n_excl:
    _notes.append(f"{_n_excl} BE / trade-to-trade stocks excluded (their delivery % is forced).")
if info.get("invalid", 0):
    _notes.append(f"{info['invalid']} invalid bhavcopy rows dropped.")
if _notes and nav == "Market":
    st.markdown('<div class="sec">Data notes</div>', unsafe_allow_html=True)
    for n_ in _notes:
        st.markdown(f"- {n_}")

# --------------------------------------------------------------------------- stock table + detail plumbing
# key -> (label, kind, python format shown via the Styler, C-style format used if the Styler is unavailable)
COLS = {
    "Symbol": ("Symbol", "text", None, None),
    "Company": ("Company", "text", None, None),
    "Price": ("Price", "num", "₹{:,.2f}", "₹%.2f"),
    "Chg_Pct": ("Chg %", "num", "{:+.2f}%", "%+.2f%%"),
    "From_52W_High": ("From 52W high", "num", "{:+.1f}%", "%+.1f%%"),
    "RS_1M": ("vs Nifty 1M", "num", "{:+.1f}%", "%+.1f%%"),
    "Dist_200DMA": ("Above 200 DMA", "num", "{:+.1f}%", "%+.1f%%"),
    "Range_Pct": ("Range %", "num", "{:.1f}%", "%.1f%%"),
    "Today_X": ("Delivery today x", "num", "{:.1f}x", "%.1fx"),
    "Deliv_3D_Ratio": ("3D delivery x", "num", "{:.1f}x", "%.1fx"),
    "Deliv_Per_Chg": ("Deliv % change", "num", "{:+.1f}", "%+.1f"),
    "Net_Flow_1M": ("Net flow 1M", "num", "{:+.1f}", "%+.1f"),
    "Last5_X": ("Last 5D delivery x", "num", "{:.1f}x", "%.1fx"),
    "Score": ("Score", "progress100", None, None),
    "Signal": ("Signal", "text", None, None),
    "Age": ("Age", "text", None, None),
    "Entry_Zone": ("Entry zone", "text", None, None),
    "Entry_Status": ("Price vs zone", "text", None, None),
    "SL": ("Stop loss", "num", "₹{:,.2f}", "₹%.2f"),
    "Risk_Pct": ("Risk %", "num", "{:.1f}%", "%.1f%%"),
    "T1": ("Target 1", "num", "₹{:,.2f}", "₹%.2f"),
    "RR_Net": ("R:R", "num", "{:.2f}", "%.2f"),
    "Fresh": ("Fresh", "text", None, None),
    "Reentry": ("Re-entry", "text", None, None),
    "Tier_Note": ("Why this tier", "text", None, None),
    "Sector": ("Sector", "text", None, None),
    "Ret_1D": ("1D %", "num", "{:+.2f}%", "%+.2f%%"),
    "Ret_5D": ("5D %", "num", "{:+.2f}%", "%+.2f%%"),
    "Ret_10D": ("10D %", "num", "{:+.2f}%", "%+.2f%%"),
    "MCap_Cr": ("Market cap", "num", "₹{:,.0f} Cr", "₹%.0f Cr"),
    "Vol_vs_Avg": ("Volume vs avg", "num", "{:.2f}x", "%.2fx"),
    "Delivery_Pct": ("Delivery %", "num", "{:.1f}%", "%.1f%%"),
    "Activity_Score": ("Activity", "progress100", None, None),
    "Flow_1M": ("Net flow 1M", "num", "{:+.1f}%", "%+.1f%%"),
    "Flow_Chg": ("Change", "num", "{:+.1f} pts", "%+.1f pts"),
    "Ret_1M": ("1M %", "num", "{:+.2f}%", "%+.2f%%"),
    "Footprint": ("Footprint", "text", None, None),
    "Signals": ("Signals", "num", "{:d}", "%d"),
    "Net_Deliv_Cr": ("Net delivery 1M", "num", "₹{:+,.1f} Cr", "₹%+.1f Cr"),
    "Vol_X": ("Volume 5D vs 20D", "num", "{:.2f}x", "%.2fx"),
    "Deal_Net_Cr": ("Bulk/block net 30D", "num", "₹{:+,.1f} Cr", "₹%+.1f Cr"),
    "Top_Buyer": ("Biggest buyer", "text", None, None),
    "Insider_Net_Cr": ("Insider net", "num", "₹{:+,.2f} Cr", "₹%+.2f Cr"),
    "Why": ("Signals seen", "text", None, None),
    "Share_%": ("Share of sector money", "num", "{:.1f}%", "%.1f%%"),
    "Cum_%": ("Cumulative", "num", "{:.1f}%", "%.1f%%"),
    "PE": ("P/E", "num", "{:.1f}", "%.1f"),
    "PB": ("P/B", "num", "{:.2f}", "%.2f"),
    "EPS": ("EPS", "num", "₹{:,.1f}", "₹%.1f"),
    "Payout_Pct": ("Payout %", "num", "{:.0f}%", "%.0f%%"),
    "Div_Cover": ("Div cover", "num", "{:.1f}x", "%.1fx"),
    "Profit_Cr": ("Net profit Cr", "num", "₹{:,.0f}", "₹%.0f"),
    "Insider_Pct": ("Insider %", "num", "{:.0f}%", "%.0f%%"),
    "Cash_Cr": ("Cash Cr", "num", "₹{:,.0f}", "₹%.0f"),
    "Debt_Cr": ("Debt Cr", "num", "₹{:,.0f}", "₹%.0f"),
    "Debt_Assets": ("Debt / assets", "num", "{:.2f}", "%.2f"),
}
BUY_COLS = ["Symbol", "Company", "Price", "Chg_Pct", "Score", "Signal", "Age", "Entry_Zone", "Entry_Status",
            "SL", "Risk_Pct", "T1", "RR_Net", "Fresh", "Reentry", "Tier_Note", "Sector"]
FA_COLS = ["Symbol", "Company", "Price", "Chg_Pct", "PE", "PB", "EPS", "Payout_Pct", "Div_Cover", "Profit_Cr",
           "Insider_Pct", "Cash_Cr", "Debt_Cr", "Debt_Assets", "MCap_Cr", "Ret_1M", "Signal", "Sector"]
MOM_COLS = ["Symbol", "Company", "Price", "MCap_Cr", "Ret_1D", "Ret_5D", "Ret_10D", "Ret_1M", "Vol_vs_Avg",
            "Delivery_Pct", "Activity_Score", "Sector"]
FP_COLS = ["Symbol", "Company", "Price", "Footprint", "Signals", "Net_Deliv_Cr", "Vol_X", "Deal_Net_Cr", "Top_Buyer",
           "Insider_Net_Cr", "Ret_1M", "Why", "Sector"]
FPS_COLS = ["Symbol", "Company", "Share_%", "Cum_%", "Net_Deliv_Cr", "Footprint", "Signals", "Vol_X", "Deal_Net_Cr",
            "Top_Buyer", "Ret_1M", "Why"]
SIGN_COLS = ["Net_Deliv_Cr", "Deal_Net_Cr", "Insider_Net_Cr", "Chg_Pct", "Ret_1D", "Ret_5D", "Ret_10D", "Flow_1M", "Flow_Chg", "Ret_1M"]


def col_config(keys, use_c_format):
    cfg = {}
    for k in keys:
        label, kind, _pyf, cf = COLS[k]
        if kind == "num":
            cfg[k] = st.column_config.NumberColumn(label, format=cf if use_c_format else None)
        elif kind == "progress100":
            cfg[k] = st.column_config.ProgressColumn(label, min_value=0, max_value=100, format="%d")
        else:
            cfg[k] = st.column_config.TextColumn(label, pinned=(k == "Symbol"),
                                                 width="medium" if k in ("Company", "Tier_Note", "Sector") else None)
    return cfg


def try_style(view, keys):
    """Styler = white cells (readable on any theme), green/red change columns, comma-formatted prices.
    Returns None if pandas' Styler is unavailable (the plain table is used then)."""
    try:
        fm = {k: COLS[k][2] for k in keys if k in COLS and COLS[k][2]}
        return U.style_table(view[keys], fm, [k for k in SIGN_COLS if k in keys])
    except Exception:
        return None


def show_df(df, **kw):
    """Any plain table (deals, history, ...): same readable white styling when possible."""
    df = df.reset_index(drop=True)
    try:
        obj = U.style_table(df)
    except Exception:
        obj = df
    if kw.get("width") == "stretch" and df.shape[1] <= 8:      # few columns: do not spread them across the whole screen
        kw["width"] = "content"
    return st.dataframe(obj, **kw)


def _pick(key, syms):
    """Any cell tapped -> remember the symbol and reset every table's selection (so the same row can be reopened)."""
    r_ = U.clicked_row(st.session_state.get(key))
    if r_ is not None and 0 <= r_ < len(syms):
        st.session_state["_pending"] = syms[r_]
        st.session_state["_nonce"] = st.session_state.get("_nonce", 0) + 1


def tick_filter(d, cols, key, max_values=40):
    """Excel-style tick-box filter above a table: for each given text column every value gets a tick box (all ticked =
    no filter). Returns the filtered frame. Columns with too many different values are skipped."""
    cols = [c for c in cols if c in d.columns and 1 < d[c].dropna().astype(str).nunique() <= max_values]
    if not cols:
        return d
    keep = pd.Series(True, index=d.index)
    boxes = {}
    for c in cols:
        vals = sorted(d[c].dropna().astype(str).unique())
        boxes[c] = [(v, f"flt_{key}_{c}_{v}") for v in vals]
    n_off = sum(1 for c in cols for _v, k in boxes[c] if st.session_state.get(k) is False)
    with st.popover(f"Filter{f' ({n_off} hidden)' if n_off else ''}"):
        for c in cols:
            def _all(c=c, v=True):
                for _x, k in boxes[c]:
                    st.session_state[k] = v
            h1, h2, h3 = st.columns([3, 1, 1])
            h1.markdown(f"**{COLS[c][0] if c in COLS else c}**")
            h2.button("All", key=f"fa_{key}_{c}", on_click=_all, kwargs={"c": c, "v": True})
            h3.button("None", key=f"fn_{key}_{c}", on_click=_all, kwargs={"c": c, "v": False})
            grid = st.columns(3 if len(boxes[c]) > 6 else 2)
            for i, (v, k) in enumerate(boxes[c]):
                grid[i % len(grid)].checkbox(v, value=True, key=k)
    for c in cols:
        off = [v for v, k in boxes[c] if st.session_state.get(k) is False]
        if off:
            keep &= ~d[c].astype(str).isin(off)
    out = d[keep]
    if len(out) < len(d):
        st.caption(f"Showing {len(out)} of {len(d)} rows (filter on).")
    return out


def _caps_map():
    """{symbol key: market cap Rs Cr}: from the daily job's file, else fetched (cached). {} when unreachable."""
    try:
        d = with_fundamentals(pd.DataFrame({"Symbol": ALL_SYMS}))
        got = {X.sym_key(s_): v for s_, v in zip(d.Symbol, d.MCap_Cr) if pd.notna(v)}
        if got:
            return got
    except Exception:
        pass
    if time.time() - float(st.session_state.get("_mcap_fail", 0)) < 600:
        return {}
    try:
        return {X.sym_key(s_): v for s_, v in _market_caps().items()}
    except Exception:
        st.session_state["_mcap_fail"] = time.time()
        return {}


def add_mcap_col(d):
    if d.empty or "Symbol" not in d.columns or ("MCap_Cr" in d.columns and d["MCap_Cr"].notna().any()):
        return d
    return d.assign(MCap_Cr=pd.to_numeric(d.Symbol.map(X.sym_key).map(_caps_map()), errors="coerce"))


for _c, (_lab, _grp, _pf, _cf) in CS.FIELDS.items():
    COLS.setdefault(_c, (_lab, "num", _pf, _cf))


def saved_screens() -> dict:
    """The user's own screens. They live in the page link (?my=...), so a bookmark keeps them."""
    if "my_screens" not in st.session_state:
        st.session_state["my_screens"] = CS.decode(getattr(st, "query_params", {}).get("my", ""))
    return st.session_state["my_screens"]


def store_screens(saved: dict):
    st.session_state["my_screens"] = saved
    link = getattr(st, "query_params", None)
    if link is None:
        return
    if saved:
        link["my"] = CS.encode(saved)
    elif "my" in link:
        del link["my"]


def stock_table(d, name, kind="buy", max_height=640, extra=None, columns=None):
    view = U.prepare_view(add_mcap_col(d)).reset_index(drop=True)
    view = tick_filter(view, ["Signal", "Footprint", "Entry_Status", "Fresh", "Age", "Sector"], f"{name}_{st.session_state.get('_nonce', 0)}").reset_index(drop=True)
    keys = [c for c in {"buy": BUY_COLS, "mom": MOM_COLS, "fp": FP_COLS, "fps": FPS_COLS, "fa": FA_COLS, "own": columns or BUY_COLS}[kind] if c in view.columns]
    if "MCap_Cr" in view.columns and "MCap_Cr" not in keys and "Price" in keys:
        keys.insert(keys.index("Price") + 1, "MCap_Cr")
    elif "MCap_Cr" in view.columns and "MCap_Cr" not in keys:
        keys.insert(min(2, len(keys)), "MCap_Cr")
    if "MCap_Cr" in keys and kind == "fa":                      # keep it next to the price here too
        keys.remove("MCap_Cr")
        keys.insert(keys.index("Price") + 1, "MCap_Cr")
    if extra and extra in view.columns and extra not in keys and "Chg_Pct" in keys:
        keys.insert(keys.index("Chg_Pct") + 1, extra)          # the number this screen is sorted by
    key = f"tbl_{name}_{st.session_state.get('_nonce', 0)}"
    syms = tuple(view.Symbol)
    sty = try_style(view, keys)
    st.dataframe(sty if sty is not None else view[keys], hide_index=True, width="stretch",
                 height=U.table_height(len(view), max_px=max_height),
                 column_config=col_config(keys, sty is None),
                 on_select=lambda k=key, s=syms: _pick(k, s), selection_mode="single-cell", key=key)
    st.caption("Tap anywhere on a row to open the stock. Click a column header to sort.")


def _fmt(v, f, dash="-"):
    try:
        return f.format(v) if pd.notna(v) else dash
    except Exception:
        return dash


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _external(symbol):
    return X.fetch_all(symbol)          # raises if every site failed, so an empty answer is never cached


def external_data(symbol):
    try:
        return _external(symbol)
    except Exception:
        return {}


ESTAT = U.ESTAT

PLAN_FAIL_TXT = {
    "breakdown": "price has broken below its range", "wide_range": "30-day range is wider than 40%",
    "risk_too_wide": f"stop would be more than {E.PLAN_MAX_RISK_PCT:.0f}% away",
    "resistance_near": "resistance is too close to the first target",
    "rr_low": f"reward:risk after costs is below {E.PLAN_MIN_RR_NET}",
    "new_listing": "recently listed, not enough history",
}


def _position_calc(k, entry, sl, rr_net):
    c1, c2, c3 = st.columns(3)
    cap = c1.number_input("Capital (₹)", min_value=10000.0, value=float(st.session_state.get("pos_cap", 500000.0)),
                          step=50000.0, key=f"{k}_pos_cap")
    risk = c2.number_input("Risk per trade (%)", min_value=0.1, max_value=5.0,
                           value=float(st.session_state.get("pos_risk", 1.0)), step=0.25, key=f"{k}_pos_risk")
    mx = c3.number_input("Max position (% of capital)", min_value=5.0, max_value=100.0,
                         value=float(st.session_state.get("pos_max", 20.0)), step=5.0, key=f"{k}_pos_max")
    st.session_state["pos_cap"], st.session_state["pos_risk"], st.session_state["pos_max"] = cap, risk, mx
    ps = U.position_size(cap, risk, entry, sl, mx)
    if not ps["ok"]:
        c_warn(ps["error"])
        return
    chips([("Quantity", f"{ps['qty']:,} shares", f"at entry ₹{entry:,.2f}", ""),
           ("Position value", f"₹{ps['value']:,.0f}", f"{ps['position_pct']:.1f}% of capital", ""),
           ("Loss if stop hits", f"₹{ps['risk_amt']:,.0f}", f"{ps['risk_pct_actual']:.2f}% of capital (stop ₹{sl:,.2f})", "r")])
    if ps["capped"]:
        st.caption(f"Capped by the {mx:.0f}% max position, so the real risk is below the {risk:.2f}% you asked for.")
    if ps["error"]:
        c_warn(ps["error"])
    try:
        if rr_net is not None and float(rr_net) < 1.5:
            c_warn(f"Net reward:risk is only {float(rr_net):.2f} - thin for the risk taken.")
    except (TypeError, ValueError):
        pass


def _outside_view(ext, r):
    """Fundamentals (Screener.in) and technical rating (TradingView), shown directly - nothing hidden."""
    scn, tv = ext.get("screener") or {}, ext.get("tradingview") or {}
    st.markdown('<div class="sec">Outside view: fundamentals and technicals</div>', unsafe_allow_html=True)
    if not scn and not tv:
        st.caption("Screener.in / TradingView data could not be loaded right now (the sites may be blocking this server). "
                   "Use the buttons above.")
        return
    if scn:
        have = dict(scn.get("ratios", []))
        items = [(n, have[n], "", "") for n in X.RATIO_ORDER if n in have]
        chips([(n, v, f"Screener.in, {scn.get('basis', '')}" if i == 0 else "", c) for i, (n, v, _d, c) in enumerate(items)])
        if scn.get("pros") or scn.get("cons"):
            cp, cc = st.columns(2)
            with cp:
                st.markdown("**Pros** (Screener's automatic checklist)")
                for t in scn.get("pros", []):
                    st.markdown(f"- {t}")
            with cc:
                st.markdown("**Cons**")
                for t in scn.get("cons", []):
                    st.markdown(f"- {t}")
    if tv:
        def _n(x, f="{:,.1f}"):
            try:
                return f.format(float(x))
            except (TypeError, ValueError):
                return "-"
        tone = "g" if "buy" in tv["rating"].lower() else "r" if "sell" in tv["rating"].lower() else "y"
        px = tv.get("close")
        def _vs(ma):
            try:
                return f"price {(float(px) / float(ma) - 1) * 100:+.1f}% vs it"
            except (TypeError, ValueError, ZeroDivisionError):
                return ""
        chips([("TradingView rating", tv["rating"], f"moving averages {tv['ma_rating']} · oscillators {tv['osc_rating']}", tone),
               ("RSI (14, daily)", _n(tv.get("rsi")), "above 70 stretched, below 30 weak", ""),
               ("ADX trend strength", _n(tv.get("adx")), "above 25 = trending", ""),
               ("50-day average", "₹" + _n(tv.get("sma50"), "{:,.2f}"), _vs(tv.get("sma50")), ""),
               ("200-day average", "₹" + _n(tv.get("sma200"), "{:,.2f}"), _vs(tv.get("sma200")), "")])
    st.caption("Outside data is read from the public pages of these sites when you open a stock (cached for 6 hours). "
               "It can be missing or delayed. Screener's pros and cons are machine generated.")


def _trim_words(text, limit=100):
    w = str(text).split()
    if len(w) <= limit:
        return " ".join(w)
    cut = " ".join(w[:limit])
    i = cut.rfind(". ")
    return cut[:i + 1] if i > len(cut) * 0.5 else cut.rstrip(",;") + "…"


@st.cache_data(ttl=7 * 86400, show_spinner=False)
def _about_text(sym, company, sector, about, origin, key_set):
    """80-100 words on what the company does. With an ANTHROPIC_API_KEY secret, Claude (Haiku) writes it from the
    description; without one, the description itself is shortened to about 100 words."""
    if not about:
        return "", ""
    key = _secret("ANTHROPIC_API_KEY") if key_set else ""
    if key:
        try:
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=25,
                              headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                              json={"model": "claude-haiku-5-5", "max_tokens": 300, "messages": [{"role": "user", "content":
                                    f"Company: {company} ({sym}), sector: {sector}.\nDescription from {origin}:\n{about}\n\n"
                                    "Write 80 to 100 words, plain English, on what this company does: products or services, "
                                    "main customers or markets, how it earns. Use only facts in the description. No numbers "
                                    "that are not in it, no opinion, no advice. Output only the paragraph."}]})
            t = r.json()["content"][0]["text"].strip()
            if 40 <= len(t.split()) <= 140:
                return t, f"Summary written by Claude from the {origin} description"
        except Exception:
            pass
    return _trim_words(about), f"{origin} company description, shortened"


@st.cache_data(ttl=7 * 86400, show_spinner=False)
def _yahoo_about(sym):
    """Yahoo Finance's business summary, used when Screener.in gave no description. Raises when empty (not cached)."""
    import yfinance as yf
    t = (yf.Ticker(f"{sym}.NS").info or {}).get("longBusinessSummary", "")
    if not t:
        raise ValueError("no summary")
    return t


def _about_block(sym, company, sector, ext):
    """Same section on the Stock page and in the pop-up opened from a sector or a screen."""
    ab, origin = (ext.get("screener") or {}).get("about", ""), "Screener.in"
    if not ab:
        try:
            ab, origin = _yahoo_about(sym), "Yahoo Finance"
        except Exception:
            ab = ""
    t, src = _about_text(sym, company, sector, ab, origin, bool(_secret("ANTHROPIC_API_KEY")))
    st.markdown('<div class="sec">What the company does</div>', unsafe_allow_html=True)
    if t:
        st.write(t)
        st.caption(src)
    else:
        c_note("No company description could be loaded right now (Screener.in and Yahoo Finance gave nothing). "
               "Use the Screener.in or Tickertape button above.")


@st.cache_data(ttl=3600, show_spinner=False)
def _monthly_file(mtime):
    return pd.read_csv(os.path.join(E.DATA_DIR, E.MONTHLY_CSV))


def _monthly_rows(sym):
    """(12 months of this stock's volume, True when it is the daily job's long history)."""
    short = E.monthly_volume(hist[hist.Symbol == sym])
    try:
        mt = os.path.getmtime(os.path.join(E.DATA_DIR, E.MONTHLY_CSV))
        d = _monthly_file(mt)
        d = d[d.Symbol == sym].sort_values("Month")
        if not d.empty and d.Month.iloc[-1] >= short.Month.iloc[-1]:
            return d.tail(12), True
    except Exception:
        pass
    return short, False


def _volume_section(sym):
    """Last-day and 20-day average volume (shares and Rs Cr), then month by month."""
    try:
        v = E.symbol_view(hist, sym)[["Date", "TTL_TRD_QNTY", "CLOSE_PRICE", "DELIV_QTY"]].dropna(subset=["TTL_TRD_QNTY", "CLOSE_PRICE"])
        v["Date"] = pd.to_datetime(v["Date"])
        v["Val"] = v.TTL_TRD_QNTY * v.CLOSE_PRICE / 1e7
        if len(v) < 2:
            return
        last, w = v.iloc[-1], v.tail(20)
        x = last.TTL_TRD_QNTY / w.TTL_TRD_QNTY.mean() if w.TTL_TRD_QNTY.mean() else float("nan")
        st.markdown('<div class="sec">Volume</div>', unsafe_allow_html=True)
        chips([("Last day volume", f"{last.TTL_TRD_QNTY:,.0f} sh", f"₹{last.Val:,.1f} Cr on {last.Date:%d %b}", ""),
               ("20-day average", f"{w.TTL_TRD_QNTY.mean():,.0f} sh", f"₹{w.Val.mean():,.1f} Cr a day, {len(w)} sessions", ""),
               ("Last day vs 20D", f"{x:.2f}x" if pd.notna(x) else "-", "", "g" if pd.notna(x) and x >= 1.5 else "")])
        m, full = _monthly_rows(sym)
        t = pd.DataFrame({"Month": pd.to_datetime(m.Month + "-01").dt.strftime("%b %Y").values,
                          "Sessions": m.Sessions.values, "Traded (shares)": m.Shares.values, "Traded (₹ Cr)": m.Cr.values,
                          "Avg per day (shares)": (m.Shares / m.Sessions).values,
                          "Delivery %": (m.Deliv / m.Shares * 100).values}).iloc[::-1]
        st.markdown("**Month-wise volume**")
        st.dataframe(t.style.format({"Traded (shares)": "{:,.0f}", "Traded (₹ Cr)": "{:,.0f}",
                                     "Avg per day (shares)": "{:,.0f}", "Delivery %": "{:.0f}%"}, na_rep="-"),
                     hide_index=True, width="stretch", height=36 * (len(t) + 1) + 3)
        st.caption("The top month is still running." if full else
                   "Only about 3 months are loaded, so the oldest month is partial. The 12-month table appears after "
                   "the next daily job run.")
    except Exception:
        pass


def render_detail(sym, k):
    m = scr[scr.Symbol == sym]
    if m.empty:
        c_note(f"{sym} is not in the screener universe (below the liquidity filter or excluded).")
        return
    r = m.iloc[0]
    g = E.symbol_view(hist, sym).tail(80)

    def G(name, default=None):
        return r[name] if name in r.index and pd.notna(r[name]) else default

    sig = str(G("Signal", "-"))
    scls = "g" if sig in ACC else "r" if sig == "Distribution" else "y"
    _co = str(G("Company", ""))
    pcls = {"High priority": "g", "Research": "g", "Avoid": "r"}.get(str(G("Priority", "")), "y")
    st.markdown(f'<div class="dh"><span class="dsym">{esc(sym)}</span>'
                f'<span class="dsec">{esc(_co) if _co and _co != sym else ""}</span>'
                f'<span class="dsec">{esc(G("Sector", ""))}</span>'
                f'<span class="pill {scls}">{esc(sig)}</span><span class="pill {pcls}" title="{esc(PRIO_HELP.get(str(G('Priority', '')), ''))}">{esc(G("Priority", ""))}</span></div>',
                unsafe_allow_html=True)
    with st.spinner("Loading Screener.in / TradingView / Tickertape..."):
        ext = external_data(sym)
    tt_url = ext.get("tickertape_url") or X.tickertape_fallback_url(sym, _co if _co != sym else "")
    lk1, lk2, lk3, _lk4 = st.columns([1, 1, 1, 3])
    with lk1:
        st.link_button("TradingView chart", U.tradingview_url(sym), use_container_width=True)
    with lk2:
        st.link_button("Screener.in", ext.get("screener", {}).get("url") or U.screener_url(sym), use_container_width=True)
    with lk3:
        st.link_button("Tickertape", tt_url, use_container_width=True)
    _mc = _caps_map().get(X.sym_key(sym))
    _hits = screens_for(sym)
    chips([("Market cap", f"₹{_mc:,.0f} Cr" if _mc else "-", "", ""),
           ("In your screens", str(len(_hits)), "listed below" if _hits else "not in any screen today",
            "g" if _hits else "")])
    if _hits:
        st.markdown('<div class="sec">This stock is in these screens</div>', unsafe_allow_html=True)
        st.markdown("\n".join(f"- **{esc(title_)}** ({esc(cat_)})" for cat_, title_ in _hits))
    _about_block(sym, _co, str(G("Sector", "")), ext)
    if G("Is_New_Listing", False):
        c_warn(f"Recently listed - only {len(g)} sessions of history. No score, signal or trade plan yet.")
        chips([("Last price", f"₹{r.Price:,.2f}", f"{r.Chg_Pct:+.2f}% that day", "g" if r.Chg_Pct >= 0 else "r")])
        show_df(g.iloc[::-1][["Date", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE"]]
                .assign(Date=lambda d: pd.to_datetime(d.Date).dt.strftime("%d %b %Y"))
                .rename(columns={"OPEN_PRICE": "Open", "HIGH_PRICE": "High", "LOW_PRICE": "Low", "CLOSE_PRICE": "Close"}),
                hide_index=True)
        return
    if G("Has_Split_Adjust", False):
        c_warn("Split/bonus detected - prices and quantities are auto-adjusted. Verify ratios.")
    if G("Wide_Range", False):
        c_warn(f"30-day range is very wide ({G('Range_Pct', 0):.1f}%) - no trade plan is issued for such stocks.")

    try:
        _fp = footprint_table()
        _f = _fp[_fp.Symbol == sym]
        if not _f.empty:
            f_ = _f.iloc[0]
            st.markdown('<div class="sec">Big-money footprint</div>', unsafe_allow_html=True)
            chips([("Footprint", f"{f_.Footprint} ({int(f_.Signals)}/6)", str(f_.Why), "g" if f_.Signals >= 3 else ""),
                   ("Net delivery 1M", f"₹{f_.Net_Deliv_Cr:+,.1f} Cr" if pd.notna(f_.Net_Deliv_Cr) else "-",
                    "delivered value, up days minus down days", "g" if (pd.notna(f_.Net_Deliv_Cr) and f_.Net_Deliv_Cr > 0) else "r"),
                   ("Bulk/block 30D", f"₹{f_.Deal_Net_Cr:+,.1f} Cr", str(f_.Top_Buyer) or "no deals logged", ""),
                   ("Insider 7D", f"₹{f_.Insider_Net_Cr:+,.2f} Cr", "", "")])
    except Exception:
        pass

    _volume_section(sym)

    score = int(G("Score", 0))
    bstat = str(G("Buying_Status", "-"))
    chips([
        ("Last price", f"₹{r.Price:,.2f}", f"{r.Chg_Pct:+.2f}% today", "g" if r.Chg_Pct >= 0 else "r"),
        ("Accumulation score", f"{score}/100", sig, "g" if score >= 65 else "y" if score >= 35 else "r"),
        ("Buying status", bstat, f"{int(G('Buy_Weeks', 0))}/4 weeks net buying",
         "g" if bstat in ("Continuing", "Just started") else "y" if bstat == "Fading" else "r"),
        ("Price vs entry zone", ESTAT.get(str(G("Entry_Status", "")), "-"), f"{G('Entry_Gap', 0):+.1f}% vs entry",
         "g" if G("Entry_Status") == "In zone" else "y"),
    ])

    _tn = str(G("Tier_Note", ""))
    if _tn:
        st.caption(f"Why this tier: {_tn}")

    st.markdown('<div class="sec">Trade plan</div>', unsafe_allow_html=True)
    if bool(G("Plan_Valid", False)):
        e_ = float(r.Entry)
        chips([
            ("Entry zone", f"₹{r.Entry_Low:,.2f} - {r.Entry_High:,.2f}", f"entry ₹{e_:,.2f}", ""),
            ("Stop loss", f"₹{r.SL:,.2f}", f"-{r.Risk_Pct:.1f}% from entry", "r"),
            ("Target 1", f"₹{r.T1:,.2f}", f"+{(r.T1 / e_ - 1) * 100:.1f}%", "g"),
            ("Target 2", f"₹{r.T2:,.2f}", f"+{(r.T2 / e_ - 1) * 100:.1f}%", "g"),
            ("Target 3", f"₹{r.T3:,.2f}", f"+{(r.T3 / e_ - 1) * 100:.1f}%", "g"),
        ])
        st.caption(f"{G('Plan_Status', '')}  Net reward:risk to T1 after costs: {_fmt(G('RR_Net'), '{:.2f}')}  ·  "
                   f"idea valid until {G('Valid_Until', '-')}  ·  time-stop after {int(G('Time_Stop_Days', 15))} sessions.")
        st.markdown('<div class="sec">Position size</div>', unsafe_allow_html=True)
        _position_calc(k, float(r.Entry), float(r.SL), G("RR_Net"))
    else:
        _fails = [PLAN_FAIL_TXT.get(x, x) for x in str(G("Plan_Fail", "")).split(",") if x]
        c_note("No valid trade plan: " + ("; ".join(_fails) if _fails else "plan rules not met"))

    st.markdown('<div class="sec">Why it is flagged</div>', unsafe_allow_html=True)
    why = [f"Delivered quantity over the last month is <b>{r.Deliv_Qty_X:.2f}x</b> the previous two-month average; "
           f"delivery % changed <b>{r.Deliv_Per_Chg:+.1f} pts</b>.",
           f"Net buy flow <b>{r.Net_Flow_1M:+.0f}%</b> (prior 2M: {r.Net_Flow_3M:+.0f}%); "
           f"{int(G('Acc_Days', 0))} accumulation days vs {int(G('Dist_Days', 0))} distribution days in the last 21.",
           f"Setup: <b>{esc(G('Setup', '-'))}</b>, stage: <b>{esc(G('Stage', '-'))}</b> "
           f"(30D range ₹{G('Range_Lo', 0):,.2f} - ₹{G('Range_Hi', 0):,.2f})."]
    rs = G("RS_1M")
    if rs is not None:
        why.append(f"Relative strength vs Nifty (1M): <b>{rs:+.1f}%</b>.")
    bk = float(G("Bulk_Net_Cr", 0) or 0)
    if abs(bk) > 0.01:
        why.append(f"Bulk/block deals today: <b>₹{bk:+,.2f} Cr</b> net ({int(G('Deals_Today', 0))} deals).")
    if any(x in str(G("Reentry", "")) for x in ("Second", "Repeat", "SL hit")):
        why.append(f"Re-entry status: <b>{esc(G('Reentry'))}</b>.")
    for w in why:
        st.markdown(f'<div class="why">{w}</div>', unsafe_allow_html=True)

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.68, 0.32], vertical_spacing=0.04,
                        subplot_titles=("Price with plan", "Delivery %"))
    fig.add_trace(go.Candlestick(x=g.Date, open=g.OPEN_PRICE, high=g.HIGH_PRICE, low=g.LOW_PRICE,
                                 close=g.CLOSE_PRICE, name=sym), row=1, col=1)
    fig.add_trace(go.Scatter(x=g.Date, y=g.CLOSE_PRICE.rolling(20).mean(), name="20 DMA",
                             line=dict(color="#f59e0b", width=1.3)), row=1, col=1)
    if bool(G("Plan_Valid", False)):
        for lvl, col, name in [(r.Entry, "#f97316", "Entry"), (r.SL, "#ef4444", "SL"), (r.T1, "#22c55e", "T1"),
                               (r.T2, "#22c55e", "T2"), (r.T3, "#22c55e", "T3")]:
            fig.add_hline(y=lvl, line_dash="dot", line_color=col, annotation_text=f"{name} {lvl:,.1f}",
                          annotation_position="right", annotation_font=dict(color="#000000", size=12), row=1, col=1)
    colors = np.where((g.CLOSE_PRICE >= g.PREV_CLOSE).values, "#22c55e", "#ef4444")
    fig.add_trace(go.Bar(x=g.Date, y=g.DELIV_PER, marker_color=colors), row=2, col=1)
    fig.add_hline(y=r.Deliv_Per_3M, line_dash="dash", line_color="#94a3b8", row=2, col=1)
    fig.update_layout(height=560, showlegend=False, xaxis_rangeslider_visible=False, margin=dict(l=10, r=80, t=36, b=10))
    style_fig(fig)
    st.plotly_chart(fig, width="stretch", theme=None, key=f"{k}_price")

    _outside_view(ext, r)

    st.markdown('<div class="sec">Full delivery data</div>', unsafe_allow_html=True)
    with st.container():
        dodq = G("Deliv_Qty_DoD", 0); dodp = G("Deliv_Per_DoD", 0); d3r = G("Deliv_3D_Ratio", 1.0)
        dv1 = G("Deliv_Val_1M_Cr"); to1 = G("Turnover_1M_Cr", 0); tox = G("Turnover_X", 0)
        chips([
            ("Delivered qty 1M / prior 2M", f"{r.Deliv_Qty_X:.2f}x", f"{int(r.Deliv_Qty_1M):,} vs {int(r.Deliv_Qty_3M):,}", ""),
            ("Delivery % (1M)", f"{r.Deliv_Per_1M:.1f}%", f"prior 2M {r.Deliv_Per_3M:.1f}%", ""),
            ("Delivered value (1M)", _fmt(dv1, "₹{:,.1f} Cr"), "", ""),
            ("Today's delivery vs 3M avg", f"{G('Today_X', 0):.2f}x", "", ""),
            ("Delivery qty vs yesterday", f"{dodq:+.0f}%", "", "g" if dodq > 50 else "r" if dodq < -30 else ""),
            ("Delivery % vs yesterday", f"{dodp:+.2f} pts", "", ""),
            ("3-day vs previous 3-day", f"{d3r:.2f}x", "", "g" if d3r > 1.5 else "r" if d3r < 0.7 else ""),
            ("Fresh activity", str(G("Fresh", "None")), f"last 5 days: {G('Last5', '-')}", ""),
            ("Turnover (1M)", f"₹{to1:,.1f} Cr", f"{tox:.2f}x vs prior 2M" if tox else "", ""),
            ("Trades per day (1M)", f"{int(G('Trades_1M_Avg', 0)):,}", "", ""),
            ("Vs 200 DMA", _fmt(G("Dist_200DMA"), "{:+.1f}%"), "", ""),
            ("From 52-week high", _fmt(G("From_52W_High"), "{:+.1f}%"), "", ""),
        ])
        st.markdown("**Score breakdown (points)**")
        parts = [("Delivery", "Score_Delivery"), ("Delivery %", "Score_DeliveryPct"), ("Flow", "Score_Flow"),
                 ("Consistency", "Score_Trend"), ("Setup", "Score_Setup"), ("Price strength", "Score_Structure"),
                 ("Activity", "Score_Activity")]
        chips([(lab, f"{int(G(key, 0))}", "", "") for lab, key in parts])
        try:
            n_ = 25
            tbl = g.tail(n_ + 1).copy()
            tbl["Deliv_Qty"] = pd.to_numeric(tbl["DELIV_QTY"], errors="coerce").fillna(0).astype(int)
            tbl["Deliv_%"] = pd.to_numeric(tbl["DELIV_PER"], errors="coerce").round(2)
            tbl["DoD_Qty_%"] = (tbl["Deliv_Qty"].pct_change(1) * 100).round(1)
            tbl["DoD_Deliv_%"] = tbl["Deliv_%"].diff(1).round(2)
            tbl["Close"] = pd.to_numeric(tbl["CLOSE_PRICE"], errors="coerce").round(2)
            tbl["Chg_%"] = ((tbl["Close"] / pd.to_numeric(tbl["PREV_CLOSE"], errors="coerce") - 1) * 100).round(2)
            tbl["Date"] = pd.to_datetime(tbl["Date"]).dt.strftime("%a, %d %b %Y")
            tbl = tbl.iloc[::-1].head(n_).reset_index(drop=True)
            st.markdown(f"**Last {n_} sessions**")
            show_df(tbl[["Date", "Close", "Chg_%", "Deliv_Qty", "DoD_Qty_%", "Deliv_%", "DoD_Deliv_%"]],
                         hide_index=True, width="content", height=36 * (len(tbl) + 1) + 3,
                         column_config={"Close": st.column_config.NumberColumn(format="₹%.2f"),
                                        "Chg_%": st.column_config.NumberColumn("Chg %", format="%+.2f%%"),
                                        "Deliv_Qty": st.column_config.NumberColumn("Deliv qty", format="%d"),
                                        "DoD_Qty_%": st.column_config.NumberColumn("Qty vs prev day", format="%+.1f%%"),
                                        "Deliv_%": st.column_config.NumberColumn("Deliv %", format="%.2f%%"),
                                        "DoD_Deliv_%": st.column_config.NumberColumn("Deliv % chg", format="%+.2f")})
        except Exception as ex:
            c_warn(f"Session table error: {ex}")
        try:
            wf = E.weekly_flows(g, 12)
            fig2 = go.Figure(go.Bar(x=[d.strftime("%d %b") for d, _ in wf], y=[f for _, f in wf],
                                    marker_color=["#22c55e" if f > 0 else "#ef4444" for _, f in wf]))
            fig2.update_layout(height=300, margin=dict(l=10, r=10, t=56, b=10),
                               title=dict(text="Weekly net delivery buying (12 weeks)", x=0.01,
                                          font=dict(color="#000000", size=18)))
            fig2.update_yaxes(title_text="Net delivered shares", tickformat=".2s")
            style_fig(fig2, title_size=18)
            st.plotly_chart(fig2, width="stretch", theme=None, key=f"{k}_wk")
        except Exception:
            pass
        rh = E.reentry_history(sym, limit=30, outcomes=outcomes)
        if not rh.empty:
            st.markdown("**Earlier signals on this stock**")
            show_df(rh, hide_index=True, width="stretch",
                         column_config={"Price": st.column_config.NumberColumn(format="₹%.2f"),
                                        "Entry": st.column_config.NumberColumn(format="₹%.2f"),
                                        "SL": st.column_config.NumberColumn(format="₹%.2f"),
                                        "SL_Hit": st.column_config.CheckboxColumn("SL hit later?")})
        dsub = deals[deals.Symbol == sym] if deals is not None and not deals.empty and not DEALS_STALE else pd.DataFrame()
        if not dsub.empty:
            st.markdown("**Bulk / block deals today**")
            show_df(A.deals_table(dsub, limit=50), hide_index=True, width="stretch",
                         column_config={"Value_Cr": st.column_config.NumberColumn("Value", format="₹%.2f Cr"),
                                        "Qty": st.column_config.NumberColumn(format="%d"),
                                        "Price": st.column_config.NumberColumn(format="₹%.2f")})
        isub = insider[insider.Symbol == sym] if insider is not None and not insider.empty else pd.DataFrame()
        if not isub.empty:
            st.markdown("**Insider / promoter trades (7 days)**")
            show_df(isub, hide_index=True, width="stretch",
                         column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                        "Qty": st.column_config.NumberColumn(format="%d")})


@st.dialog("Stock", width="large")
def detail_dialog(sym):
    render_detail(sym, "dlg")


# --------------------------------------------------------------------------- Screens
@st.cache_data(ttl=3600, show_spinner=False)
def _market_caps():
    caps = X.fetch_market_caps()
    if not caps:
        raise RuntimeError("market cap source unreachable")     # an exception is never cached, so a good answer is used for 1 hour
    return caps


@st.cache_data(ttl=3600, show_spinner=False)
def _footprint_cached(asof_s, log_mt):
    log = FP.load_deals_log(os.path.join(E.DATA_DIR, FP.DEALS_LOG))
    old = scr[~scr.Is_New_Listing.astype(bool)] if "Is_New_Listing" in scr.columns else scr
    fp = FP.build_footprint(old, hist, log, insider, asof_s)
    if not fp.empty:
        fp["Fp_Rank"] = fp["Signals"] + fp["Net_Deliv_Cr"].rank(pct=True).fillna(0) * 0.99
    return fp


def footprint_table():
    """Big-money footprints for every screened stock (cached; rebuilt when the deal log or the data date changes)."""
    try:
        p = os.path.join(E.DATA_DIR, FP.DEALS_LOG)
        mt = os.path.getmtime(p) if os.path.exists(p) else 0.0
        return _footprint_cached(f"{asof:%Y-%m-%d}", mt)
    except Exception:
        return pd.DataFrame()


def _sector_footprint(title, app_sectors, key):
    """Inside one sector: which few stocks carry the money (delivery + volume + deals), then every stock by score."""
    _sector_history(title)
    fp = footprint_table()
    dd = FP.sector_drilldown(fp, app_sectors)
    sd = pool[pool.Sector.isin(list(app_sectors))].sort_values(["Score", "Deliv_Qty_X"], ascending=False)
    st.markdown(f'<div class="sec">{esc(title)} · where the money went · {len(sd)} stocks</div>', unsafe_allow_html=True)
    if dd["n"] == 0:
        c_note("No footprint data for this sector's stocks yet.")
    else:
        (c_ok if str(dd["verdict"]).startswith(("Concentrated", "Only")) else c_note)(dd["verdict"])
        try:
            _tot = float(dd["table"]["Net_Deliv_Cr"].sum())
            chips([("Sector net delivery 1M", f"₹{_tot:+,.0f} Cr", f"sum of {dd['n']} stocks, up days minus down days",
                    "g" if _tot > 0 else "r")])
        except Exception:
            pass
        t = dd["table"]
        stock_table(t[t["Share_%"] > 0].head(15) if (t["Share_%"] > 0).any() else t.head(10), key + "_fp", "fps", max_height=520)
        st.caption("Share = the stock's part of the sector's net delivered money last month (delivered value on up days "
                   "minus down days). Delivery shows that big money was involved, not who it was.")
    with st.expander(f"All {len(sd)} stocks in {title} by signal score"):
        stock_table(sd, key + "_all", "buy", max_height=420)


def _with_mcap(d):
    """Market cap (Rs Cr) for the momentum tables: the daily job's value when the snapshot has it, else fetched here
    (cached for an hour). If the source is unreachable the column is simply left out."""
    if "MCap_Cr" in d.columns and d["MCap_Cr"].notna().any():
        return d
    if time.time() - float(st.session_state.get("_mcap_fail", 0)) < 600:      # source was down a moment ago: do not wait again
        c_note("Market cap is not available right now (the data source did not answer).")
        return d
    try:
        return X.add_market_cap(d.drop(columns=["MCap_Cr"], errors="ignore"), _market_caps())
    except Exception:
        st.session_state["_mcap_fail"] = time.time()
        c_note("Market cap is not available right now (the data source did not answer). Retrying in 10 minutes.")
        return d


def _flag(df, col):
    return df[col].fillna(False).astype(bool) if col in df.columns else pd.Series(False, index=df.index)


FUND_COLS = ["ROE", "ROA", "ROIC", "Debt_Equity", "Current_Ratio", "Div_Yield", "Sales_Cr", "Sales_Growth",
             "Net_Margin", "Op_Margin", "EPS_Growth", "PS", "EV_EBITDA", "MCap_Cr", "PE", "PB", "EPS", "Payout_Pct", "Div_Cover", "Profit_Cr", "Insider_Pct", "Cash_Cr", "Debt_Cr",
             "Debt_Assets"]


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _fundamentals_cached(mtime):
    p = os.path.join(E.DATA_DIR, X.FUND_CSV)
    d = pd.read_csv(p, dtype={"Key": str}) if mtime else X.fetch_fundamentals()
    if d.empty:
        raise RuntimeError("no fundamentals")          # never cached, so it is tried again
    return d


def with_fundamentals(base):
    """`base` with company financials joined on; the columns exist (blank) even when the source is unreachable."""
    d = base.drop(columns=[c for c in FUND_COLS if c in base.columns])
    f = pd.DataFrame(columns=["Key"] + FUND_COLS)
    p = os.path.join(E.DATA_DIR, X.FUND_CSV)
    mt = os.path.getmtime(p) if os.path.exists(p) else 0.0
    if mt or time.time() - float(st.session_state.get("_fund_fail", 0)) >= 600:
        try:
            f = _fundamentals_cached(mt)
        except Exception:
            st.session_state["_fund_fail"] = time.time()
    f = f.reindex(columns=["Key"] + FUND_COLS).set_index("Key")
    keys = d.Symbol.map(X.sym_key)
    for c in FUND_COLS:
        d[c] = pd.to_numeric(keys.map(f[c]), errors="coerce")
    return d


def _volume_today(d):
    last = hist[hist.Date == hist.Date.max()].drop_duplicates("Symbol").set_index("Symbol")["TTL_TRD_QNTY"]
    return d.assign(Volume=d.Symbol.map(last))


def _not_financial(p):
    return p.Sector.astype(str) != "Financial Services"


def _num(df, col):
    return pd.to_numeric(df[col], errors="coerce") if col in df.columns else pd.Series(float("nan"), index=df.index)


def screens_for(sym):
    """[(category, screen title)] of every screen that lists this stock today."""
    try:
        cats, src_of, _lookup, _note = screen_catalog()
    except Exception:
        return []
    hits = []
    for cat_, items in cats.items():
        for (_k, title_, _d, fn, _srt, src) in items:
            try:
                got = fn(src_of(src))
                if not got.empty and sym in set(got.Symbol):
                    hits.append((cat_, title_))
            except Exception:
                continue
    return hits


def screen_catalog():
    """(categories, data for a source name, lookup by screen key, momentum note)."""
    good_sectors, rot_label = active_good_sectors()

    def bulk_buy(p):
        return p.Bulk_Flag.astype(str).str.contains("Buy", na=False) if "Bulk_Flag" in p.columns \
            else pd.Series(False, index=p.index)

    mq = bh10[(bh10.Price >= MOM_MIN_PRICE) & (bh10.Turnover_10D_Cr >= MOM_MIN_TURNOVER_CR)] if not bh10.empty else bh10
    if not bh10.empty and "Company" not in mq.columns:
        mq = mq.assign(Company=mq.Symbol.map(lambda s_: COMPANY.get(s_, s_)))
    # category -> (key, title, description, filter, sort column, source)
    CATS = {
        "Buy ready": [
            ("actionable", "Actionable Today", "Valid trade plan, price inside the entry zone, accumulation confirmed.",
             lambda p: p[_flag(p, "Actionable")], "Score", "scr"),
            ("strong", "Strong Accumulation", "Score 80+ with every quality gate passed. The strictest list.",
             lambda p: p[p.Signal == "Strong Accumulation"], "Score", "scr"),
            ("fresh", "Fresh Delivery Spike", "Delivery jumped in the last few days. Distribution and low-volume stocks are left out.",
             lambda p: p[p.Fresh.isin(FRESH) & ~p.Signal.isin(["Distribution", "Low volume (ignore)", "Insufficient data"])], "Last5_X", "scr"),
            ("sectors", "Leading Sectors", f"Accumulation stocks from Leading or Improving sectors only (source: {rot_label}).",
             lambda p: p[p.Signal.isin(ACC) & p.Sector.isin(good_sectors)], "Score", "scr"),
            ("reentry", "Re-entry Setups", "Signalled before, went quiet, and delivery buying has returned.",
             lambda p: p[p.Signal.isin(ACC) & p.Reentry.astype(str).str.contains("Second|SL hit", na=False)], "Score", "scr"),
            ("pullback", "Pullback Setups", "Accumulation signal, down over the last week but still up over the month "
             "(a dip inside an uptrend), price not above the entry zone.",
             lambda p: p[p.Signal.isin(ACC) & (p.Ret_1W < 0) & (p.Ret_1M >= 0) & (p.Entry_Status != "Above zone (wait)")],
             "Score", "scr"),
            ("bulk", "Bulk / Block Buyers", "Accumulation stocks with a bulk or block BUY today.",
             lambda p: p[p.Signal.isin(ACC) & bulk_buy(p)], "Score", "scr"),
            ("newsig", "New Signals", "Accumulation signals appearing for the first time in the signal log.",
             lambda p: p[p.Signal.isin(ACC) & _flag(p, "New_Signal")], "Score", "scr"),
            ("allacc", "All Accumulation", "Every Accumulation and Strong Accumulation signal.",
             lambda p: p[p.Signal.isin(ACC)], "Score", "scr"),
        ],
        "Trend & breakout": [
            ("high52", "Near 52-Week High", "Within 5% of the 52-week high with net delivery buying in the last month.",
             lambda p: p[(_num(p, "From_52W_High") >= -5) & (p.Net_Flow_1M > 0)], "From_52W_High", "scr"),
            ("uptrend", "Accumulation in Uptrend", "Accumulation signal and price above its 200-day average.",
             lambda p: p[p.Signal.isin(ACC) & (_num(p, "Above_200DMA") == 1)], "Score", "scr"),
            ("beatnifty", "Beating Nifty", "Ahead of Nifty by 5%+ in a month and ahead over 3 months too, "
             "with net delivery buying.",
             lambda p: p[(_num(p, "RS_1M") >= 5) & (_num(p, "RS_3M") > 0) & (p.Net_Flow_1M > 0)], "RS_1M", "scr"),
            ("near200", "Just Above 200 DMA", "0 to 5% above the 200-day average, with net delivery buying.",
             lambda p: p[(_num(p, "Above_200DMA") == 1) & (_num(p, "Dist_200DMA") <= 5) & (p.Net_Flow_1M > 0)],
             "Net_Flow_1M", "scr"),
            ("breakout", "Breakout Today", "Price broke above its range, and the stock is not in Distribution.",
             lambda p: p[(p.Setup == "Breakout") & (p.Signal != "Distribution")], "Today_X", "scr"),
            ("tight", "Tight Base", "Price still in a narrow range (15% or less) while delivery buying goes on.",
             lambda p: p[(p.Stage == "Base (not moved)") & (p.Range_Pct <= 15) & (p.Net_Flow_1M >= 12)
                         & (p.Signal != "Distribution")], "Net_Flow_1M", "scr"),
        ],
        "Value & financials": [
            ("undervalued", "Undervalued", "Profitable, P/E below 15 and P/B below 2. Cheap can stay cheap - check why.",
             lambda p: p[(p.PE > 0) & (p.PE < 15) & (p.PB > 0) & (p.PB < 2) & (p.Profit_Cr > 0)], "MCap_Cr", "fa"),
            ("cashrich", "Cash Rich", "Cash more than total debt and at least 20% of market cap. Banks and finance left out.",
             lambda p: p[_not_financial(p) & (p.Cash_Cr > p.Debt_Cr) & (p.Cash_Cr >= 0.2 * p.MCap_Cr) & (p.Profit_Cr > 0)],
             "MCap_Cr", "fa"),
            ("lowdebt", "Low Debt vs Assets", "Debt below 10% of total assets and profitable. Banks and finance left out.",
             lambda p: p[_not_financial(p) & (p.Debt_Assets < 0.10) & (p.Profit_Cr > 0)], "MCap_Cr", "fa"),
            ("divpe", "High Dividend Payout + Low P/E", "Dividend payout above 60% and P/E below 20.",
             lambda p: p[(p.Payout_Pct > 60) & (p.PE > 0) & (p.PE < 20)], "MCap_Cr", "fa"),
            ("pbprofit", "High Profits + Low P/B", "P/B below 3, net profit above ₹1 Cr, promoter/insider holding above 50% "
             "(estimated from non-free-float shares).",
             lambda p: p[(p.PB > 0) & (p.PB < 3) & (p.Profit_Cr > 1) & (p.Insider_Pct > 50)], "MCap_Cr", "fa"),
            ("loweps", "Low Price + High EPS", "Price below ₹100 and earnings per share above ₹20.",
             lambda p: p[(p.Price < 100) & (p.EPS > 20)], "MCap_Cr", "fa"),
            ("divcover", "High Dividend Cover + Low Price", "Earnings more than 4 times the dividend and price below ₹100.",
             lambda p: p[(p.Div_Cover > 4) & (p.Price < 100)], "MCap_Cr", "fa"),
            ("retvol", "High 1M Return + High Volume", "Up more than 10% in a month with 1 lakh+ shares traded today.",
             lambda p: p[(p.Ret_1M > 10) & (p.Volume >= 100000)], "Ret_1M", "vol"),
        ],
        "Momentum (10D)": [
            ("volsurge", "Volume Surge", "Latest volume at least 1.5x the 10-day average, on an up day.",
             lambda p: p[(p.Vol_vs_Avg >= 1.5) & (p.Ret_1D > 0)], "Vol_vs_Avg", "mom"),
            ("deliv", "Rising Delivery", "Delivery above 40% and higher than its own 10-day average.",
             lambda p: p[(p.Delivery_Pct >= 40) & (p.Delivery_Trend > 0)], "Delivery_Pct", "mom"),
            ("climbers", "Steady Climbers", "Up 5%+ in 10 days with at least 6 up sessions.",
             lambda p: p[(p.Ret_10D >= 5) & (p.Positive_Days >= 6)], "Ret_10D", "mom"),
            ("activity", "Top Activity Score", "Activity 60+: a simple blend of delivery %, volume, 10D return and "
             "consistency. A heuristic, not back-tested.",
             lambda p: p[p.Activity_Score >= 60], "Activity_Score", "mom"),
        ],
        "Big money": [
            ("footprint", "Institutional Footprint", "3 or more independent signs of big-money buying: net delivery buying, "
             "rising volume, delivery above normal, bulk/block buys, insider buying.",
             lambda p: p[p.Signals >= 3], "Fp_Rank", "fp"),
            ("dealbuy", "Bulk / Block Buying (30D)", "Net bulk + block deal buying of ₹1 Cr or more in the last 30 days "
             "(the deal log builds up from each daily run).",
             lambda p: p[p.Deal_Net_Cr >= 1.0], "Deal_Net_Cr", "fp"),
            ("quiet", "Quiet Accumulation", "Money is going in (net delivery buying, 3+ buying weeks) but the price has "
             "moved less than 8% in a month: before the run, not after.",
             lambda p: p[(p.Net_Flow_1M >= 12) & (p.Buy_Weeks >= 3) & (p.Net_Deliv_Cr > 0) & (p.Ret_1M < 8)],
             "Net_Deliv_Cr", "fp"),
            ("surge3d", "3-Day Delivery Surge", "Delivery of the last 3 days at 2x or more of normal, price up today.",
             lambda p: p[(p.Deliv_3D_Ratio >= 2) & (p.Chg_Pct > 0) & (p.Signal != "Distribution")],
             "Deliv_3D_Ratio", "scr"),
            ("delivpct", "Delivery % Jump", "Monthly delivery % is 40+ and up 8 points or more.",
             lambda p: p[(p.Deliv_Per_1M >= 40) & (p.Deliv_Per_Chg >= 8) & (p.Signal != "Distribution")],
             "Deliv_Per_Chg", "scr"),
        ],
        "Avoid / wait": [
            ("extended", "Extended - Wait for Pullback", "Accumulation signal, but price is already above the entry zone.",
             lambda p: p[p.Signal.isin(ACC) & (p.Entry_Status == "Above zone (wait)")], "Score", "scr"),
            ("breakdown", "Breakdown", "Price fell below its range. Avoid fresh buys.",
             lambda p: p[p.Setup == "Breakdown"], "Chg_Pct", "scr"),
            ("dist", "Distribution", "Net selling by delivery. Avoid fresh buys.",
             lambda p: p[p.Signal == "Distribution"], "Net_Flow_1M", "scr"),
        ],
    }
    mine = saved_screens()
    if mine:
        CATS["My screens"] = [
            (f"my_{i_}", name_, CS.query_lines(spec_).replace("\n", " "),
             (lambda p, spec_=spec_: CS.apply_spec(p, spec_)), "MCap_Cr", "own")
            for i_, (name_, spec_) in enumerate(mine.items())]
    FOOT = footprint_table()
    if not FOOT.empty:
        FOOT = FOOT.copy()
        FOOT["Signal"] = FOOT["Signal"] if "Signal" in FOOT.columns else ""
    SRC = {"scr": pool, "mom": mq, "fp": FOOT}

    def _src(name):                   # financials and volume are only joined when a value screen is looked at
        if name not in SRC:
            SRC[name] = (with_fundamentals(pool) if name == "fa"
                         else _volume_today(with_fundamentals(pool)) if name == "own" else _volume_today(pool))
        return SRC[name]
    LOOKUP = {k: (t, d, fn, srt, src) for items in CATS.values() for (k, t, d, fn, srt, src) in items}
    MOM_NOTE = f"Momentum screens cover stocks priced at ₹{MOM_MIN_PRICE:,.0f}+ with 10-day average turnover of ₹{MOM_MIN_TURNOVER_CR:,.0f} Cr+."
    return CATS, _src, LOOKUP, MOM_NOTE


def _custom_columns(spec):
    picked = [c["col"] for c in spec.get("conds", [])]
    return list(dict.fromkeys(["Symbol", "Company", "Price", "MCap_Cr"] + picked + ["Chg_Pct", "Signal", "Score", "Sector"]))


def _builder(data):
    """The Create screen section: pick ratios and limits, see the matching stocks, save the screen under a name."""
    ss = st.session_state
    if "cs_rows" not in ss:
        ss["cs_rows"] = [{"id": 0, "col": "MCap_Cr", "op": "Between", "a": 5000.0, "b": 50000.0}]
        ss["cs_next"] = 1

    def _add():
        ss["cs_rows"].append({"id": ss["cs_next"], "col": "PE", "op": "Between", "a": None, "b": None})
        ss["cs_next"] += 1

    def _remove(i):
        ss["cs_rows"] = [r for r in ss["cs_rows"] if r["id"] != i]

    def _keep(key, value):          # widget state is dropped when the page is left, so the rows keep a copy
        if key not in ss:
            ss[key] = value
        return key

    st.markdown('<div class="sec">Create your screen</div>', unsafe_allow_html=True)
    st.caption("Choose a ratio, then the limit. Example: Market cap, Between, 5000 and 50000. Leave a box empty for no limit.")
    for row in ss["cs_rows"]:
        i = row["id"]
        c1, c2, c3, c4, c5 = st.columns([4, 2, 2, 2, 1], vertical_alignment="bottom")
        row["col"] = c1.selectbox("Ratio", list(CS.FIELDS), key=_keep(f"cs_col_{i}", row["col"]), format_func=CS.label)
        row["op"] = c2.selectbox("Condition", CS.OPS, key=_keep(f"cs_op_{i}", row["op"]))
        between = row["op"] == "Between"
        row["a"] = c3.number_input("From" if between else "Value", key=_keep(f"cs_a_{i}", row["a"]), format="%g", step=1.0)
        row["b"] = c4.number_input("To", key=_keep(f"cs_b_{i}", row["b"]), format="%g", step=1.0) if between else None
        c5.button("✕", key=f"cs_del_{i}", on_click=_remove, args=(i,), help="Remove this condition")
    st.button("➕ Add condition", on_click=_add, key="cs_add")
    logic = st.radio("Match", ["All conditions (AND)", "Any one condition (OR)"], horizontal=True,
                     key=_keep("cs_logic", ss.get("cs_logic_v", "All conditions (AND)")))
    ss["cs_logic_v"] = logic
    f1, f2 = st.columns(2)
    sectors = f1.multiselect("Sectors (empty = all)", sorted(data.Sector.dropna().astype(str).unique()),
                             key=_keep("cs_sec", ss.get("cs_sec_v", [])))
    signals = f2.multiselect("Signal (empty = all)", sorted(data.Signal.dropna().astype(str).unique()),
                             key=_keep("cs_sig", ss.get("cs_sig_v", [])))
    ss["cs_sec_v"], ss["cs_sig_v"] = sectors, signals
    spec = {"conds": [{k: r[k] for k in ("col", "op", "a", "b")} for r in ss["cs_rows"]],
            "any": logic.startswith("Any"), "sectors": sectors, "signals": signals}
    text = CS.query_lines(spec)
    if text:
        st.markdown("**Query**")
        st.code(text, language=None)

    d = CS.apply_spec(data, spec)
    if "MCap_Cr" in d.columns:
        d = d.sort_values("MCap_Cr", ascending=False)
    empty = [CS.FIELDS[c["col"]][0] for c in spec["conds"] if c["col"] in data.columns and not data[c["col"]].notna().any()]
    if empty:
        c_warn("No data yet for: " + ", ".join(empty) + ". It fills in after the daily job has run.")
    st.markdown(f'<div class="sec">Result · {len(d)} stocks</div>', unsafe_allow_html=True)
    s1, s2 = st.columns([3, 1], vertical_alignment="bottom")
    name = s1.text_input("Screen name", key="cs_name", placeholder="e.g. Mid cap value").strip()
    if s2.button("Save screen", key="cs_save", use_container_width=True):
        if not name:
            c_warn("Type a name for the screen first.")
        elif not text:
            c_warn("Add at least one limit first.")
        else:
            store_screens({**saved_screens(), name: spec})
            c_ok(f"Saved '{name}'. It is under My screens. Press Ctrl+D to bookmark this page - the bookmark keeps it.")
    if d.empty:
        c_note("No stock matches these conditions.")
        return
    stock_table(d, "builder", "own", columns=_custom_columns(spec))
    st.download_button("Download CSV", d[[c for c in _custom_columns(spec) if c in d.columns]].to_csv(index=False).encode(),
                       f"my_screen_{asof:%Y%m%d}.csv", "text/csv")


def _mcap_range(d, key):
    """Two boxes above a screen's table: keep only stocks inside this market cap range."""
    c1, c2, _c3 = st.columns([2, 2, 4])
    lo = c1.number_input("Market cap from (₹ Cr)", min_value=0.0, value=None, step=500.0, format="%g", key=f"lo_{key}")
    hi = c2.number_input("Market cap to (₹ Cr)", min_value=0.0, value=None, step=500.0, format="%g", key=f"hi_{key}")
    lo = lo if isinstance(lo, (int, float)) else None
    hi = hi if isinstance(hi, (int, float)) else None
    if lo is None and hi is None:
        return d
    return CS.apply_spec(add_mcap_col(d), {"conds": [{"col": "MCap_Cr", "op": "Between", "a": lo, "b": hi}]})


def page_screens(slot):
    CATS, _src, LOOKUP, MOM_NOTE = screen_catalog()
    if "screen" not in st.session_state:
        st.session_state.screen = None

    def _open(k):
        st.session_state.screen = k

    def _count(fn, src):
        try:
            return len(fn(_src(src)))
        except Exception:
            return 0

    screen = st.session_state.screen
    if screen is None or screen not in LOOKUP:
        with slot:
            names = ["➕ Create screen"] + list(CATS)
            cat = st.pills("Category", names, default="Buy ready", key="cat", label_visibility="collapsed") or "Buy ready"
        if cat == "➕ Create screen":
            _builder(_src("own"))
            return
        st.caption(f"{len(pool):,} liquid stocks scanned · data as of {asof:%d %b %Y}"
                   + (f" · {MOM_NOTE}" if cat == "Momentum (10D)" else ""))
        items = CATS[cat]
        PER_ROW = 4
        for i in range(0, len(items), PER_ROW):
            cols = st.columns(PER_ROW)
            for col, (k, title, desc, fn, _srt, src) in zip(cols, items[i:i + PER_ROW]):
                n_ = _count(fn, src)
                with col:
                    with st.container(key=f"card_{k}"):
                        st.markdown(f'<div class="ct">{esc(title)}</div><div class="cd">{esc(desc)}</div>'
                                    f'<div class="cn">{n_} {"stock" if n_ == 1 else "stocks"}</div>', unsafe_allow_html=True)
                        st.button("View stocks →", key=f"open_{k}", on_click=_open, args=(k,), use_container_width=True)
        return

    title, desc, fn, srt, src = LOOKUP[screen]
    with slot:
        st.button("← All screens", key="back", on_click=_open, args=(None,))
    d = fn(_src(src))
    if srt in d.columns:
        d = d.sort_values(srt, ascending=False)
    st.markdown(f'<div class="sec">{esc(title)}</div><div class="hint">{esc(desc)} · {len(d)} stocks · {asof:%d %b %Y}'
                f'{(" · " + esc(MOM_NOTE)) if src == "mom" else ""}</div>', unsafe_allow_html=True)
    if src == "fa":
        if not _src("fa").PE.notna().any():
            c_warn("Company financials could not be loaded right now. Try again after 10 minutes.")
            return
        st.caption("Financials from TradingView (trailing 12 months / latest quarter) and can be late or wrong - check "
                   "the company's results before acting. Only liquid stocks (₹5 Cr+ a day) are screened.")
    if not d.empty:
        d = _mcap_range(d, screen)
    if src == "own":
        def _delete(n=title):
            store_screens({k_: v_ for k_, v_ in saved_screens().items() if k_ != n})
            _open(None)
        st.button("Delete this screen", key="del_screen", on_click=_delete)
    if d.empty:
        c_note("No stock matches today. Strict screens are often empty - that is normal.")
        return
    if src == "mom":
        d = _with_mcap(d)
    stock_table(d, f"{src}_{screen}", {"scr": "buy", "mom": "mom", "fp": "fp", "fa": "fa", "vol": "buy", "own": "own"}[src],
                extra=srt if src in ("scr", "vol") else None,
                columns=_custom_columns(saved_screens().get(title, {})) if src == "own" else None)
    st.download_button("Download CSV", d.to_csv(index=False).encode(), f"{screen}_{asof:%Y%m%d}.csv", "text/csv")


# --------------------------------------------------------------------------- Sectors
QCOL = {"Leading": "#16a34a", "Improving": "#f97316", "Weakening": "#d97706", "Lagging": "#dc2626"}
QCHIP = {"Leading": "g", "Improving": "g", "Weakening": "y", "Lagging": "r"}
SRC_EXCEL, SRC_DELIV = "Fortnightly Excel", "Delivery data"


@st.cache_data(ttl=60, show_spinner=False)
def _load_fortnights(data_dir, stamp):
    return FN.load_with_folder(data_dir)


def _fortnight_data():
    """(history, files read, problems): data/fortnightly_flows.csv plus every file in data/nsdl/."""
    try:
        paths = [FN.history_path(E.DATA_DIR)]
        folder = os.path.join(E.DATA_DIR, FN.FOLDER)
        if os.path.isdir(folder):
            paths += [os.path.join(folder, n) for n in sorted(os.listdir(folder))]
        stamp = tuple((p, os.path.getmtime(p)) for p in paths if os.path.exists(p))
        return _load_fortnights(E.DATA_DIR, stamp)
    except Exception as ex:
        return pd.DataFrame(columns=FN.HISTORY_COLS), [], [str(ex)]


def fn_history():
    return _fortnight_data()[0]


def rotation_source():
    """Which data drives sector rotation: the uploaded fortnightly Excel once there is one, else the delivery data.
    The Sectors page and the 'Leading Sectors' screen both use this, so they never disagree."""
    has = len(fn_history()) > 0
    pick = st.session_state.get("rot_src")
    if pick == SRC_EXCEL and not has:
        pick = None
    return pick or (SRC_EXCEL if has else SRC_DELIV)


def active_good_sectors():
    """(set of this app's sector names that are Leading / Improving, short label of the data used)."""
    if rotation_source() == SRC_EXCEL:
        try:
            rot = FN.rotation(fn_history())
            good, unmatched = FN.good_app_sectors(rot, pool.Sector.dropna().astype(str).unique())
            if not rot.empty and len(unmatched) < len(rot):
                return good, f"fortnightly Excel, {rot.Latest_Date.iloc[0]}"
        except Exception:
            pass
    try:
        sr = E.sector_rotation(pool)
        if sr is not None and not sr.empty:
            lab = "delivery data" if rotation_source() == SRC_DELIV else "delivery data - Excel sector names did not match"
            return set(sr[sr.Quadrant.isin(["Leading", "Improving"])].Sector), lab
    except Exception:
        pass
    return set(), "no sector data"


def _flow_heatmap(hist_, key, last_n=8):
    """Sector x fortnight heatmap of FPI net flow (% of AUC when AUC is known, else amount). Green = buying, red =
    selling; a row that is green all the way across is continuous buying."""
    m = FN.flows_table(hist_)
    if m.empty:
        c_note("Not enough data for the heatmap yet.")
        return
    pct = FN.pct_table(hist_, m)
    z = (pct if pct is not None and pct.notna().sum().sum() >= max(3, m.size // 3) else m).copy()
    unit = "% of AUC" if z is not m and pct is not None and z.equals(pct) else "₹ Cr"
    z = z[sorted(z.columns)[-last_n:]]
    z = z.loc[z.notna().any(axis=1)]
    z = z.assign(_o=z.iloc[:, -3:].mean(axis=1)).sort_values("_o", ascending=True).drop(columns="_o")      # best on top
    cap = float(np.nanpercentile(np.abs(z.values), 95)) or 1.0
    labels = [pd.Timestamp(c).strftime("%d %b") for c in z.columns]
    fig = go.Figure(go.Heatmap(
        z=z.values, x=labels, y=list(z.index), zmid=0, zmin=-cap, zmax=cap,
        colorscale=[[0, "#b91c1c"], [0.5, "#ffffff"], [1, "#15803d"]],
        text=np.where(np.isfinite(z.values), np.round(z.values, 1 if unit == "₹ Cr" else 2).astype(str), ""),
        texttemplate="%{text}", textfont=dict(size=12, color="#000000"), xgap=2, ygap=2,
        hovertemplate="<b>%{y}</b><br>%{x}: %{z:+.2f} " + unit + "<extra></extra>", colorbar=dict(title=unit)))
    fig.update_layout(height=max(320, 26 * len(z) + 90), margin=dict(l=10, r=10, t=10, b=10),
                      xaxis=dict(side="top", type="category"), yaxis=dict(automargin=True))
    style_fig(fig)
    st.plotly_chart(fig, width="stretch", theme=None, key=key)
    st.caption(f"Each box = one fortnight's FPI net flow ({unit}). Green all across = continuous buying; sorted by the last 3 fortnights.")


def _flow_bar(sec, col, title, key):
    d = sec[["Sector", col, "Quadrant"]].dropna().sort_values(col, ascending=True)
    fig = go.Figure(go.Bar(x=d[col], y=d.Sector, orientation="h",
                           marker_color=[QCOL.get(q, "#9ca3af") for q in d.Quadrant],
                           text=[f"{v:+.1f}" for v in d[col]], textposition="outside", textfont=dict(color="#000000", size=12),
                           hovertemplate="<b>%{y}</b><br>%{x:+.1f}<extra></extra>"))
    fig.update_layout(height=max(320, 24 * len(d) + 70), margin=dict(l=10, r=40, t=10, b=10), xaxis=dict(title=title),
                      yaxis=dict(automargin=True))
    fig.add_vline(x=0, line_color="#6b7280")
    style_fig(fig)
    st.plotly_chart(fig, width="stretch", theme=None, key=key)


def _sectors_delivery():
    try:
        sec = E.sector_rotation(pool)
    except Exception as ex:
        sec = pd.DataFrame(); st.error(f"Sector error: {ex}")
    if sec is None or sec.empty:
        c_warn("Sector data is not available.")
        return
    qc = sec.groupby("Quadrant").size().to_dict()
    chips([(q, f"{int(qc.get(q, 0))} sectors", "", QCHIP[q]) for q in QCOL])
    st.markdown('<div class="hint">Bars = net buy flow of the last month from delivery data (green = Leading / Improving, '
                'red = Lagging). Leading and Improving sectors are where institutions are adding.</div>', unsafe_allow_html=True)
    try:
        _flow_bar(sec, "Flow_1M", "Net buy flow, last month (%)", "sec_bar")
    except Exception as ex:
        c_warn(f"Chart unavailable: {ex}")

    show = [c for c in ["Sector", "Quadrant", "Flow_1M", "Flow_Chg", "Acc_Pct", "Stocks", "Ret_1M"] if c in sec.columns]
    sv = tick_filter(sec.sort_values("Flow_Chg", ascending=False).reset_index(drop=True), ["Quadrant"], "secd").reset_index(drop=True)
    cfg = {"Sector": st.column_config.TextColumn("Sector", pinned=True),
           "Quadrant": st.column_config.TextColumn("Quadrant"),
           "Flow_1M": st.column_config.NumberColumn("Net flow 1M"),
           "Flow_Chg": st.column_config.NumberColumn("Change"),
           "Acc_Pct": st.column_config.ProgressColumn("Accumulating", min_value=0, max_value=100, format="%d%%"),
           "Stocks": st.column_config.NumberColumn("Stocks", format="%d"),
           "Ret_1M": st.column_config.NumberColumn("1M return")}
    sty = None
    try:
        fm = {"Flow_1M": "{:+.1f}%", "Flow_Chg": "{:+.1f} pts", "Ret_1M": "{:+.1f}%"}
        sty = U.style_table(sv[show], fm, ["Flow_1M", "Flow_Chg", "Ret_1M"], signal_col="_", zone_col="_")
    except Exception:
        cfg["Flow_1M"] = st.column_config.NumberColumn("Net flow 1M", format="%+.1f%%")
        cfg["Flow_Chg"] = st.column_config.NumberColumn("Change", format="%+.1f pts")
        cfg["Ret_1M"] = st.column_config.NumberColumn("1M return", format="%+.1f%%")
    ev = st.dataframe(sty if sty is not None else sv[show], hide_index=True, width="stretch",
                      height=U.table_height(len(sv), max_px=520),
                      on_select="rerun", selection_mode="single-cell", key="sec_tbl", column_config=cfg)
    st.caption("Tap anywhere on a sector row to list its stocks.")
    _row = U.clicked_row(ev)
    if _row is not None and 0 <= _row < len(sv):
        chosen = sv.iloc[_row].Sector
        _sector_footprint(chosen, [chosen], "sec")


def _continuous_block(groups):
    """Sectors with FPI buying in a row (NSDL fortnights). Tap a row to look inside that sector."""
    cb = FP.continuous_buying(fn_history())
    if cb.empty:
        return
    st.markdown('<div class="sec">Continuous FPI buying</div>', unsafe_allow_html=True)
    top = cb[cb.Streak >= 2].reset_index(drop=True)
    if top.empty:
        c_note("No sector has two or more fortnights of net buying in a row in the saved history.")
        return
    long_ = top[top.Streak >= 6]
    if long_.empty:
        c_note(f"No sector has 3 months (6 fortnights) of continuous buying yet. Longest run: {int(top.Streak.max())} "
               f"fortnights ({top.Streak.max() / 2:.1f} months). A missing fortnight report breaks a run on purpose.")
    else:
        c_ok(f"{len(long_)} sector(s) with 3+ months of continuous FPI buying.")
    v = top.rename(columns={"Streak": "Fortnights", "Total_Cr": "Net buy (₹ Cr)", "Since": "Buying since"})
    v["Stocks here"] = [int(pool.Sector.isin(groups[u]).sum()) if u in groups else 0 for u in v.Sector]
    _fp = footprint_table()

    def _sector_deliv(u):
        try:
            return float(FP.sector_drilldown(_fp, groups[u])["table"]["Net_Deliv_Cr"].sum()) if u in groups else np.nan
        except Exception:
            return np.nan
    v["Stock delivery 1M"] = [_sector_deliv(u) for u in v.Sector]
    cols_ = ["Sector", "Fortnights", "Months", "Net buy (₹ Cr)", "Stock delivery 1M", "Buying since", "Stocks here"]
    ev = st.dataframe(v[cols_], hide_index=True, width="stretch", height=U.table_height(len(v), max_px=420),
                      on_select="rerun", selection_mode="single-cell", key="cb_tbl",
                      column_config={"Sector": st.column_config.TextColumn("Sector", pinned=True, width="large"),
                                     "Fortnights": st.column_config.NumberColumn("Fortnights in a row", format="%d"),
                                     "Months": st.column_config.NumberColumn("Months", format="%.1f"),
                                     "Net buy (₹ Cr)": st.column_config.NumberColumn("Net buy (₹ Cr)", format="%,.0f"),
                                     "Stocks here": st.column_config.NumberColumn("Stocks here", format="%d"),
                                     "Stock delivery 1M": st.column_config.NumberColumn(
                                         "Stocks' net delivery 1M (₹ Cr)", format="%,.0f",
                                         help="Sum over this sector's stocks of delivered value on up days minus down days, last month")})
    st.caption("Tap a sector row to see which of its stocks carry the money.")
    r_ = U.clicked_row(ev)
    if r_ is not None and 0 <= r_ < len(v):
        u = v.iloc[r_].Sector
        if u in groups:
            _sector_footprint(u, groups[u], "cb")
        else:
            c_note(f"'{u}' has no matching sector in this app's stock list (NSDL groups it differently), so its stocks cannot be listed.")


def _sectors_excel():
    rot = FN.rotation(fn_history())
    if rot.empty:
        c_note("The saved fortnightly data has no usable flows yet. If your file holds total holdings, upload one more fortnight.")
        return
    groups = FN.app_sectors_by_upload(pool.Sector.dropna().astype(str).unique(), rot.Sector.tolist())
    rot = rot.copy()
    rot["Stocks"] = rot.Sector.map(lambda u: int(pool.Sector.isin(groups[u]).sum()) if u in groups else np.nan)
    pct = str(rot.Basis.iloc[0]) == "pct"
    n_fn = len(FN.fortnights(fn_history()))
    qc = rot.groupby("Quadrant").size().to_dict()
    chips([(q, f"{int(qc.get(q, 0))} sectors", "", QCHIP[q]) for q in QCOL])
    _continuous_block(groups)
    unit = "as % of the sector's AUC (so big sectors do not win just by size)" if pct else "in the unit of your file"
    _latest = pd.Timestamp(rot.Latest_Date.iloc[0])
    st.markdown(f'<div class="hint">Latest fortnight ending {esc(rot.Latest_Date.iloc[0])}: net flow {unit}. {n_fn} fortnight(s) saved. '
                'Leading and Improving sectors are where money is coming in (from your uploaded file).</div>', unsafe_allow_html=True)
    _age = (pd.Timestamp(asof) - _latest).days
    if _age > 25:
        c_warn(f"The newest FPI fortnight in your history ended {_age} days ago ({_latest:%d %b %Y}). NSDL has published newer "
               "reports: add them to data/nsdl on GitHub, otherwise this rotation is out of date.")
    if n_fn < 2:
        c_note("Only one fortnight so far: sectors are split by the sign of the flow. Add the next fortnight to see "
               "Improving and Weakening sectors.")
    try:
        _flow_heatmap(fn_history(), "sec_heat_fn")
    except Exception as ex:
        c_warn(f"Chart unavailable: {ex}")
    if pct:
        show = ["Sector", "Quadrant", "Latest_Pct", "Previous_Pct", "Change_Pct", "Latest", "Last_4", "Stocks"]
        fm = {"Latest_Pct": "{:+.2f}%", "Previous_Pct": "{:+.2f}%", "Change_Pct": "{:+.2f} pts",
              "Latest": "{:+,.0f}", "Last_4": "{:+,.0f}"}
        labels = {"Latest_Pct": "Latest % of AUC", "Previous_Pct": "Previous %", "Change_Pct": "Change (pts)",
                  "Latest": "Latest (₹ Cr)", "Last_4": "Last 4 fortnights (₹ Cr)"}
    else:
        show = ["Sector", "Quadrant", "Latest", "Previous", "Change", "Last_4", "Stocks"]
        fm = {c: "{:+,.1f}" for c in ("Latest", "Previous", "Change", "Last_4")}
        labels = {"Latest": "Latest fortnight", "Previous": "Previous", "Change": "Change", "Last_4": "Last 4 fortnights"}
    sv = tick_filter(rot.reset_index(drop=True), ["Quadrant"], "secx").reset_index(drop=True)
    cfg = {"Sector": st.column_config.TextColumn("Sector", pinned=True),
           "Quadrant": st.column_config.TextColumn("Quadrant"),
           "Stocks": st.column_config.NumberColumn("Stocks here", format="%d")}
    sty = None
    try:
        sty = U.style_table(sv[show], fm, [c for c in fm], signal_col="_", zone_col="_")
        for c, lab in labels.items():
            cfg[c] = st.column_config.NumberColumn(lab)
    except Exception:
        for c, lab in labels.items():
            cfg[c] = st.column_config.NumberColumn(lab, format="%+.2f")
    ev = st.dataframe(sty if sty is not None else sv[show], hide_index=True, width="stretch",
                      height=U.table_height(len(sv), max_px=640),
                      on_select="rerun", selection_mode="single-cell", key="sec_tbl_fn", column_config=cfg)
    st.caption("Tap a row to list that sector's stocks. ₹ Cr = net buy / sell by foreign investors (NSDL).")
    bad = [u for u in rot.Sector if u not in groups]
    if bad:
        c_note("No stocks in this app belong to: " + ", ".join(bad) + " (their names do not match this app's sector list).")
    _row = U.clicked_row(ev)
    if _row is not None and 0 <= _row < len(sv):
        u = sv.iloc[_row].Sector
        if u not in groups:
            c_note(f"'{u}' is not matched to a sector in this app's stock list.")
        else:
            _sector_footprint(u, groups[u], "sec")


def _fortnight_table():
    """Every saved fortnight, sector-wise, oldest on the left and newest on the right. Sectors whose inflow rose
    in each of the last 3 fortnights are highlighted. Total row at the bottom."""
    m = FN.flows_table(fn_history())
    if m.empty:
        c_note("No fortnight yet. Add the NSDL file to the data/nsdl folder on GitHub.")
        return
    m = m.drop(["Sovereign", "Others"], errors="ignore")    # not stock sectors
    last = m.iloc[:, -3:]
    rising = (last.notna().all(axis=1) & (last.iloc[:, 0] < last.iloc[:, 1]) & (last.iloc[:, 1] < last.iloc[:, 2])) \
        if m.shape[1] >= 3 else pd.Series(False, index=m.index)
    n_all = m.shape[1]
    st.markdown('<div class="sec">FPI equity net flow by fortnight (₹ Cr) · green = rose in each of the last 3 fortnights</div>',
                unsafe_allow_html=True)
    only6 = n_all > 6 and st.toggle("Show only the latest 6 fortnights", value=False, key="fn_six")
    m = m.iloc[:, -6:] if only6 else m
    m.columns = [pd.Timestamp(c).strftime("%d %b %y") for c in m.columns]
    m.insert(0, "3 up", rising.reindex(m.index).map({True: "▲ rising", False: ""}))
    m = m.sort_values("3 up", ascending=False, kind="stable")
    num = [c for c in m.columns if c != "3 up"]
    total = pd.DataFrame([["", *m[num].sum(skipna=True).values]], columns=m.columns, index=[f"Total ({len(m)} sectors)"])
    v = pd.concat([m, total]).rename_axis("Sector").reset_index()
    is_tot = v.Sector.str.startswith("Total (")
    sty = (v.style.format({c: "{:,.0f}" for c in num}, na_rep="")
           .apply(lambda r: ["background-color: #bfe8cf; color: #0b3d22; font-weight: 700"
                             if (r["3 up"] and not is_tot[r.name]) else
                             "background-color: #fed7aa; color: #000; font-weight: 700" if is_tot[r.name] else ""
                             for _ in r], axis=1))
    st.dataframe(sty, hide_index=True, width="stretch", height=U.table_height(len(v), max_px=700),
                 column_config={"Sector": st.column_config.TextColumn("Sector", pinned=True)})
    st.caption("Total = sum of the sectors shown. NSDL's own Grand Total also counts Sovereign and Others, so it can differ slightly.")


def _sector_history(u):
    """One sector: every fortnight in ₹ Cr. Month and month total are merged cells, to match against the NSDL Excel."""
    m = FN.flows_table(fn_history())
    if u not in m.index:
        return
    sr = m.loc[u].dropna()
    d = pd.to_datetime(sr.index)
    df = pd.DataFrame({"d": d, "v": sr.values, "mo": d.to_period("M")}).iloc[::-1].reset_index(drop=True)
    tot = df.groupby("mo").v.sum()
    css = ("border:1px solid #f3d3b0;padding:6px 10px;")
    rows, i = [], 0
    while i < len(df):
        n = int((df.mo == df.mo[i]).sum())
        for j in range(i, i + n):
            c = "#0a7a3b" if df.v[j] > 0 else "#b42318" if df.v[j] < 0 else "#000"
            cells = (f'<td style="{css}">{df.d[j]:%d %b %Y}</td>'
                     f'<td style="{css}text-align:right;color:{c}">{df.v[j]:,.0f}</td>')
            if j == i:
                t = tot[df.mo[i]]
                cells += (f'<td rowspan="{n}" style="{css}vertical-align:middle;font-weight:600">{df.mo[i].strftime("%b %Y")}</td>'
                          f'<td rowspan="{n}" style="{css}vertical-align:middle;text-align:right;font-weight:700;'
                          f'background:#fff1e0;color:{"#0a7a3b" if t > 0 else "#b42318"}">{t:,.0f}</td>')
            rows.append(f"<tr>{cells}</tr>")
        i += n
    hd = "".join(f'<th style="{css}background:#fed7aa;color:#000;text-align:left">{h}</th>'
                 for h in ("Fortnight ending", "Net flow (₹ Cr)", "Month", "Month total (₹ Cr)"))
    st.markdown(f"**{esc(u)}: fortnight by fortnight**")
    st.markdown(f'<div style="max-height:430px;overflow:auto"><table style="border-collapse:collapse;width:100%;'
                f'font-size:0.92rem"><thead><tr>{hd}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>',
                unsafe_allow_html=True)


def _fortnight_panel():
    """How to add files (GitHub only: nobody can change the data from the app) + what has been read."""
    _h, used, _bad = _fortnight_data()
    with st.popover("", icon=":material/sync:", help="Fortnightly NSDL files"):
        st.markdown("Add the NSDL Excel file on GitHub: open the **data/nsdl** folder, then **Add file → Upload files**. "
                    "To undo a wrong file, delete it there.")
        fns = FN.fortnights(_h)
        if used:
            st.caption("Files read: " + ", ".join(used))
        if fns:
            st.markdown("**Fortnights:** " + ", ".join(fns))
            st.download_button("Download history (CSV)", _h.to_csv(index=False).encode(),
                               "fortnightly_flows.csv", "text/csv", key="fn_dl")


def page_sectors(slot):
    _next = st.session_state.pop("_rot_src_next", None)
    if _next:
        st.session_state["rot_src"] = _next
    has_fn = len(fn_history()) > 0
    _h, _used, _bad = _fortnight_data()
    if _bad:
        c_warn("Files skipped: " + "; ".join(_bad))
    _gap = FN.missing_fortnights(FN.fortnights(_h))
    if _gap:
        c_warn("Missing fortnight(s): " + ", ".join(_gap) + ". 'Previous' and 'Change' may compare with an older one.")
    _fortnight_table()
    with slot:
        src = st.segmented_control("Rotation source", [SRC_EXCEL, SRC_DELIV], default=rotation_source(),
                                   key="rot_src", label_visibility="collapsed") or rotation_source()
    if src == SRC_EXCEL and has_fn:
        _sectors_excel()
    elif src == SRC_EXCEL:
        c_note("No fortnightly data yet. Add the first NSDL Excel file to the data/nsdl folder on GitHub.")
    else:
        _sectors_delivery()


# --------------------------------------------------------------------------- Stock
def page_stock(slot):
    sym = st.session_state.get("stock_sel")            # chosen in the one search box at the top
    if sym in ALL_SYMS:
        render_detail(sym, "tab")
    else:
        c_note("Search a stock in the box at the top (name or symbol, e.g. TCS or OYO).")


# --------------------------------------------------------------------------- Market
def _index_quotes():
    """[(name, last, change %, date)] for Nifty, Sensex, Bank Nifty - the SAME series as the header and the table."""
    closes = index_closes()
    nf, _ = current_nifty()
    out = []
    for name, sym in (("Nifty 50", "^NSEI"), ("Sensex", "^BSESN"), ("Bank Nifty", "^NSEBANK")):
        if sym == "^NSEI" and nf is not None and not nf.empty:
            s = nf.set_index(pd.to_datetime(nf["Date"]))["Close"].astype(float).dropna()
        elif sym in closes.columns:
            s = closes[sym].dropna().astype(float)
        else:
            continue
        if len(s) >= 2:
            out.append((name, float(s.iloc[-1]), (float(s.iloc[-1]) / float(s.iloc[-2]) - 1) * 100, s.index[-1]))
    return out


@st.fragment(run_every=60)
def _live_strip():
    """Nifty, Sensex and Bank Nifty, refreshed every minute while the page is open."""
    try:
        q = _index_quotes()
    except Exception:
        q = []
    if not q:
        c_note("Index prices are not available right now.")
        return
    word = "live" if M.market_open() else "close"
    chips([(f"{n} ({word} {d:%d %b})", f"{v:,.0f}", f"{ch:+.2f}%", "g" if ch >= 0 else "r") for n, v, ch, d in q])
    from zoneinfo import ZoneInfo
    st.caption(f"Checked every minute (last at {datetime.now(ZoneInfo('Asia/Kolkata')):%H:%M:%S} IST). Live prices come "
               "from Yahoo Finance and can run late.")


@st.fragment(run_every=60)
def _indices_view():
    _live_strip()
    try:
        closes = index_closes()
        nf, _ = current_nifty()
        if nf is not None and not nf.empty:                  # one Nifty everywhere: the same series as the header
            own = nf.set_index(pd.to_datetime(nf["Date"]))["Close"].astype(float)
            closes = closes.reindex(closes.index.union(own.index))
            closes["^NSEI"] = own.reindex(closes.index)
        tab = M.index_table(closes)
        newest = closes.index.max()
        _old = [n for n, sym, *_ in M.INDEXES if sym in closes.columns and closes[sym].last_valid_index() is not None
                and closes[sym].last_valid_index() < newest]
        if _old:
            c_note(f"Yahoo has no price for {newest:%d %b} yet for these, so they show an earlier one: " + ", ".join(_old))
    except Exception:
        c_warn("Index data could not be loaded right now (Yahoo Finance). Try Reload in a minute.")
        return
    if tab.empty:
        c_warn("Index data came back empty.")
        return
    # cross-check each sector index against the stock-level delivery flow and the FPI (NSDL) rotation
    try:
        dr = E.sector_rotation(pool).set_index("Sector")
    except Exception:
        dr = pd.DataFrame()
    try:
        fr = FN.rotation(fn_history())
    except Exception:
        fr = pd.DataFrame()
    nd = {FN.norm_sector(k): k for k in dr.index} if not dr.empty else {}
    fq = {FN.norm_sector(u): q for u, q in zip(fr.Sector, fr.Quadrant)} if not fr.empty else {}
    flow, fpi, verdict = [], [], []
    _first_idx = {}
    for _, r in tab.iterrows():
        k = FN.norm_sector(r.Sector) if r.Sector else ""
        f = float(dr.loc[nd[k], "Flow_1M"]) if k in nd else np.nan
        q = fq.get(k, "")
        flow.append(f)
        fpi.append(q or "-")
        if r.Group != "Sector" or not np.isfinite(r.Ret_1M):
            verdict.append("")
            continue
        if k in _first_idx:                      # several indices stand for one NSDL sector: the flow is the same number
            verdict.append(f"Same sector data as {_first_idx[k]}")
            continue
        _first_idx[k] = r.Index
        votes = [r.Ret_1M > 0]
        if np.isfinite(f):
            votes.append(f > 0)
        if q:
            votes.append(q in ("Leading", "Improving"))
        verdict.append("All agree: strong" if all(votes) and len(votes) > 1 else
                       "All agree: weak" if not any(votes) and len(votes) > 1 else "Mixed" if len(votes) > 1 else "Price only")
    tab["Delivery_Flow_1M"], tab["FPI_Quadrant"], tab["Verdict"] = flow, fpi, verdict
    best = tab[tab.Group == "Sector"].sort_values("Ret_1M", ascending=False)
    if not best.empty:
        chips([("Strongest sector index (1M)", best.iloc[0].Index, f"{best.iloc[0].Ret_1M:+.1f}%", "g"),
               ("Weakest sector index (1M)", best.iloc[-1].Index, f"{best.iloc[-1].Ret_1M:+.1f}%", "r"),
               ("Indices above 50 DMA", f"{int((tab.vs_50DMA > 0).sum())} of {len(tab)}", "", ""),
               ("Indices above 200 DMA", f"{int((tab.vs_200DMA > 0).sum())} of {int(tab.vs_200DMA.notna().sum())}", "", ""),
               ("50 DMA above 200 DMA", f"{int(tab.DMA_Cross.str.startswith(('Bullish', 'Golden')).sum())} of {int((tab.DMA_Cross != '').sum())}",
                "bullish crossover state", "")])
    st.markdown('<div class="hint">One table to compare every index. <b>vs Nifty 1M</b> = the index 1-month return minus the Nifty 50 1-month return, in percentage points (Nifty is the market benchmark). <b>50 / 200 DMA</b>: bullish = 50 DMA above 200 DMA; a golden cross is the 50 crossing above (death cross is the opposite). It is a slow signal. '
                'For sector indices the last three columns check the same sector three ways: the index price, the stocks\' delivery '
                'flow, and the FPI quadrant from your NSDL upload. "All agree" is the double verification.</div>', unsafe_allow_html=True)
    tab = tick_filter(tab.sort_values(["Group", "Ret_1M"], ascending=[True, False]).reset_index(drop=True),
                      ["Group", "Verdict", "FPI_Quadrant"], "idx").reset_index(drop=True)
    tab["Delivery_Flow_1M"] = [f"{v:+.1f}%" if pd.notna(v) else "-" for v in tab["Delivery_Flow_1M"]]   # text: no "None" cells
    show = ["Index", "Chart", "Group", "Last", "Ret_1D", "Ret_1W", "Ret_1M", "Ret_3M", "RS_1M", "vs_50DMA", "vs_200DMA", "DMA_Cross",
            "Delivery_Flow_1M", "FPI_Quadrant", "Verdict"]
    fm = {"Ret_1D": "{:+.2f}%", "Ret_1W": "{:+.2f}%", "Ret_1M": "{:+.2f}%", "Ret_3M": "{:+.2f}%", "RS_1M": "{:+.2f}",
          "vs_50DMA": "{:+.2f}%", "vs_200DMA": "{:+.2f}%", "Last": "{:,.0f}"}
    cfg = {"Index": st.column_config.TextColumn("Index", pinned=True, width="medium"),
           "Group": st.column_config.TextColumn("Group"), "Last": st.column_config.NumberColumn("Last"),
           "Ret_1D": st.column_config.NumberColumn("1D %"), "Ret_1W": st.column_config.NumberColumn("1W %"),
           "Ret_1M": st.column_config.NumberColumn("1M %"), "Ret_3M": st.column_config.NumberColumn("3M %"),
           "RS_1M": st.column_config.NumberColumn("vs Nifty 1M (pts)"), "vs_50DMA": st.column_config.NumberColumn("vs 50 DMA"),
           "vs_200DMA": st.column_config.NumberColumn("vs 200 DMA"),
           "DMA_Cross": st.column_config.TextColumn("50 / 200 DMA", width="medium"),
           "Chart": st.column_config.LinkColumn("Chart", display_text="TradingView"),
           "Delivery_Flow_1M": st.column_config.TextColumn(
               "Stock delivery flow 1M", help="Average, over the sector's stocks, of net delivered value as % of delivered value in the last month. Simple average: a small stock counts the same as a large one."),
           "FPI_Quadrant": st.column_config.TextColumn("FPI quadrant"), "Verdict": st.column_config.TextColumn("Verdict", width="medium")}
    sty = None
    try:
        sty = U.style_table(tab[show], fm, ["Ret_1D", "Ret_1W", "Ret_1M", "Ret_3M", "RS_1M", "vs_50DMA", "vs_200DMA"],
                            signal_col="_", zone_col="_")
        sty = sty.map(lambda v: "color: #0a7a3b" if str(v).startswith("+") else "color: #b42318" if str(v).startswith("-") and len(str(v)) > 1
                      else "", subset=["Delivery_Flow_1M"])
    except Exception:
        for c_ in ("Ret_1D", "Ret_1W", "Ret_1M", "Ret_3M", "vs_50DMA"):
            cfg[c_] = st.column_config.NumberColumn(cfg[c_].label if hasattr(cfg[c_], "label") else c_, format="%+.2f%%")
    st.dataframe(sty if sty is not None else tab[show], hide_index=True, width="stretch",
                 height=U.table_height(len(tab), max_px=760), column_config=cfg)
    st.caption(f"Source: Yahoo Finance, latest prices, refreshed every minute (can run late). Stock delivery flow is up to {asof:%d %b %Y}. 50 / 200 DMA use 2 years of closes. An index Yahoo does not provide is simply left out.")


# What to search for, and which words a headline must contain, for each NSDL sector. NSDL's own names are too
# general for a news search ("Capital Goods", "Services"), so unrelated stories came up.
SECTOR_NEWS = {
    "Automobile and Auto Components": ('"auto stocks" OR "auto sector" OR "auto components" OR "two-wheeler" OR "car sales"',
                                       ("auto", "car", "vehicle", "two-wheeler", "ev ", "tractor", "tyre")),
    "Capital Goods": ('"capital goods" OR "engineering stocks" OR "industrial stocks" OR "capex"',
                      ("capital goods", "engineering", "industrial", "capex", "defence", "electricals", "machinery")),
    "Chemicals": ('"chemical stocks" OR "chemicals sector" OR "specialty chemicals"', ("chemical", "fertili", "agrochem")),
    "Construction": ('"infra stocks" OR "construction sector" OR "infrastructure stocks" OR "order win"',
                     ("construction", "infra", "road", "order", "railway", "epc")),
    "Construction Materials": ('"cement stocks" OR "cement sector" OR "construction materials"', ("cement", "construction material", "tiles")),
    "Consumer Durables": ('"consumer durables" OR "appliance stocks" OR "electronics stocks"', ("consumer durable", "appliance", "electronics", "ac ", "fan")),
    "Consumer Services": ('"consumer services" OR "retail stocks" OR "hotel stocks" OR "travel stocks" OR "quick commerce"',
                          ("retail", "hotel", "travel", "airline", "restaurant", "commerce", "consumer", "education", "e-commerce")),
    "Diversified": ('"diversified" conglomerate stocks India', ("diversified", "conglomerate")),
    "Fast Moving Consumer Goods": ('"FMCG stocks" OR "FMCG sector" OR "consumer goods" India', ("fmcg", "consumer goods", "packaged", "staples")),
    "Financial Services": ('"bank stocks" OR "banking sector" OR "NBFC" OR "financial stocks" India',
                           ("bank", "nbfc", "financ", "insur", "lender", "loan", "credit", "mutual fund", "broker")),
    "Forest Materials": ('"paper stocks" OR "plywood" OR "forest products" India', ("paper", "ply", "forest", "wood")),
    "Healthcare": ('"pharma stocks" OR "healthcare stocks" OR "hospital stocks" OR "pharma sector" India',
                   ("pharma", "health", "hospital", "drug", "medic", "usfda", "diagnos")),
    "Information Technology": ('"IT stocks" OR "IT sector" OR "software exports" India', ("it ", "tech", "software", "infosys", "tcs", "wipro", "ai ")),
    "Media, Entertainment & Publication": ('"media stocks" OR "media sector" OR "entertainment stocks" OR "multiplex" India',
                                           ("media", "entertainment", "multiplex", "film", "broadcast", "ott", "publication", "gaming")),
    "Metals & Mining": ('"metal stocks" OR "metals sector" OR "steel stocks" OR "mining stocks" India',
                        ("metal", "steel", "alumin", "copper", "mining", "zinc", "iron ore")),
    "Oil, Gas & Consumable Fuels": ('"oil and gas" stocks OR "OMC stocks" OR "crude oil" India stocks', ("oil", "gas", "crude", "fuel", "refin", "petrol", "omc")),
    "Power": ('"power stocks" OR "power sector" OR "renewable energy stocks" India', ("power", "energy", "solar", "renewable", "electric", "grid")),
    "Realty": ('"realty stocks" OR "real estate sector" OR "housing sales" India', ("realty", "real estate", "housing", "property", "developer")),
    "Services": ('"logistics stocks" OR "services sector" India stocks', ("logistic", "service", "shipping", "port")),
    "Telecommunication": ('"telecom stocks" OR "telecom sector" OR "tariff hike" India', ("telecom", "tariff", "jio", "airtel", "vodafone", "5g", "spectrum")),
    "Textiles": ('"textile stocks" OR "textile sector" OR "garment exports" India', ("textile", "garment", "apparel", "cotton", "yarn")),
    "Utilities": ('"utilities stocks" OR "power distribution" OR "water utility" India', ("utilit", "power", "gas distribution", "water")),
}


def _sector_query(u):
    return SECTOR_NEWS.get(u, (f'"{u}" sector India stocks', ()))[0]


def _sector_only(u, items):
    """Drop headlines that do not mention anything about the sector."""
    kw = SECTOR_NEWS.get(u, (None, ()))[1]
    if not kw or items is None:
        return items
    return [x for x in items if any(k in (x["title"] + " ").lower() for k in kw)]


@st.cache_data(ttl=1800, show_spinner=False)
def _news(topic, limit=60):
    return NW.fetch_merged(topic, limit)


@st.cache_data(ttl=1800, show_spinner=False)
def _news_many(topics, limit=40):
    return NW.fetch_many(list(topics), limit)


def _list_html(items):
    rows = []
    for x in items:
        meta = " · ".join(p for p in (x["source"], NW.age_text(x["published"])) if p)
        rows.append(f'<li style="margin:0 0 10px 0"><a href="{esc(x["link"])}" target="_blank" rel="noopener noreferrer" '
                    f'style="color:#000;font-weight:600;text-decoration:none">{esc(x["title"])}</a>'
                    f'<br><span style="color:#4b4b4b;font-size:0.85rem">{esc(meta)}</span></li>')
    return f'<ul style="padding-left:1.1rem;margin:0.3rem 0">{"".join(rows)}</ul>'


def _more(key, step):
    st.session_state[key] = st.session_state.get(key, step) + step


def _show_topic(title, items, key, step=4):
    """`step` headlines, then a More button that adds `step` more each time until the list ends."""
    if title:
        st.markdown(f'<div class="sec">{esc(title)}</div>', unsafe_allow_html=True)
    if items is None:
        c_note("News could not be loaded for this one right now.")
        return
    if not items:
        c_note("No headlines found for the last 7 days.")
        return
    shown = min(len(items), st.session_state.get(f"more_{key}", step))
    st.markdown(_list_html(items[:shown]), unsafe_allow_html=True)
    if shown < len(items):
        st.button(f"More ({len(items) - shown} left)", key=f"morebtn_{key}", on_click=_more, args=(f"more_{key}", step))
    else:
        st.caption("That is all for the last 7 days.")


_NEWS_NOTE = ("Headlines and links from Google News, including Moneycontrol, Groww, Zerodha, Upstox, Angel One, Kotak, "
              "ICICI Direct and other finance sites. Open the link for the full story. Not filtered or rated by this app.")


def _headlines(topic, key, step=6, keep=None):
    try:
        items = _news(topic, 60)
    except Exception:
        c_note("News could not be loaded right now (Google News did not answer). Try again in a few minutes.")
        return
    _show_topic("", keep(items) if keep else items, key, step)


def page_news(slot):
    t_mkt, t_flow, t_sec, t_stk = st.tabs(["Market", "FPI / DII", "Sector", "Stock"])
    with t_mkt:
        _headlines("Sensex Nifty Indian stock market", "mkt")
    with t_flow:
        _headlines("FII FPI DII flows India equities", "flow")
    with t_sec:
        secs = sorted(pool.Sector.dropna().astype(str).unique())
        sec = st.selectbox("One sector (empty = all sectors)", secs, index=None, placeholder="All sectors", key="news_sec")
        if sec:
            _headlines(_sector_query(sec), f"sec_{sec}", 6, lambda it, u=sec: _sector_only(u, it))
        else:
            with st.spinner("Loading news for every sector (about 20 seconds the first time)..."):
                res = _news_many(tuple(_sector_query(u) for u in secs), 40)
            for u in secs:
                _show_topic(u, _sector_only(u, res.get(_sector_query(u))), f"sec_{u}", 4)
    with t_stk:
        sym = st.selectbox("One stock (empty = today's top 15)", ALL_SYMS, index=None, placeholder="Top 15 by accumulation score",
                           key="news_stk",
                           format_func=lambda s_: f"{s_} - {COMPANY[s_]}" if COMPANY.get(s_) and COMPANY[s_] != s_ else s_)

        def q(sy):
            return f'"{NW.clean_company(COMPANY.get(sy, "") or sy)}" OR {sy} share'
        if sym:
            _headlines(q(sym), f"stk_{sym}", 6)
        else:
            top = pool.sort_values("Score", ascending=False).Symbol.head(15).tolist() if "Score" in pool.columns else []
            if not top:
                c_note("No stocks to show.")
            else:
                st.caption("Stocks with the highest accumulation score today. Pick any other stock above to see only that one.")
                with st.spinner("Loading news for 15 stocks (about 15 seconds the first time)..."):
                    res = _news_many(tuple(q(x) for x in top), 40)
                for x in top:
                    _show_topic(f"{x} · {COMPANY.get(x, '')}", res.get(q(x)), f"stk_{x}", 4)
    st.caption(_NEWS_NOTE)


def page_market(slot):
    with slot:
        view = st.segmented_control("Market view", ["Breadth", "Indices", "Deals", "Track record"], default="Breadth",
                                    key="mkt", label_visibility="collapsed") or "Breadth"
    if view == "Indices":
        _indices_view()
        return
    if view == "Breadth":
        if not breadth:
            st.error("Breadth could not be computed. Refresh and try again.")
            return
        p200 = breadth.get("breadth_pct_200")
        chips([
            ("Nifty trend", str(nifty_snap.get("trend", breadth.get("nifty_trend", "-"))), "latest Nifty", ""),
            ("Above 20 DMA", f"{breadth.get('breadth_pct_20', 0):.0f}%",
             f"{breadth.get('above_20dma', 0)} of {breadth.get('total_20', 0)}", "g" if breadth.get("breadth_pct_20", 0) > 50 else "r"),
            ("Above 50 DMA", f"{breadth.get('breadth_pct_50', 0):.0f}%",
             f"{breadth.get('above_50dma', 0)} of {breadth.get('total_50', 0)}", "g" if breadth.get("breadth_pct_50", 0) > 50 else "r"),
            ("Above 200 DMA", "N/A" if p200 is None or pd.isna(p200) else f"{p200:.0f}%",
             "needs 200 sessions" if p200 is None or pd.isna(p200) else f"{breadth.get('above_200dma', 0)} of {breadth.get('total_200', 0)}",
             "" if p200 is None or pd.isna(p200) else "g" if p200 > 50 else "r"),
            ("Advances / declines", f"{breadth.get('advances', 0)} / {breadth.get('declines', 0)}", "today", ""),
        ])
        pct50 = breadth.get("breadth_pct_50", 0) or 0
        msg = ("Strong breadth - 70%+ of stocks are above their 50 DMA." if pct50 >= 70 else
               "Neutral to mildly bullish - be selective." if pct50 >= 50 else
               "Cautious - fewer than half of stocks are above their 50 DMA; keep position size small." if pct50 >= 30 else
               "Weak breadth - fewer than 30% of stocks are above their 50 DMA.")
        (c_ok if pct50 >= 70 else c_note if pct50 >= 50 else c_warn if pct50 >= 30 else c_bad)(msg)
        if nifty_snap:
            chips([("Nifty 1W", _fmt(nifty_snap.get("ret_1w"), "{:+.2f}%"), "", ""),
                   ("Nifty 1M", _fmt(nifty_snap.get("ret_1m"), "{:+.2f}%"), "", ""),
                   ("Nifty 3M", _fmt(nifty_snap.get("ret_3m"), "{:+.2f}%"), "", ""),
                   ("From 52W high", _fmt(nifty_snap.get("from_52w_high"), "{:+.1f}%"), "", "")])
        if fiidii:
            chips([("FII net (₹ Cr)", f"{fiidii.get('fii_net', 0):+,.0f}", "", "g" if fiidii.get("fii_net", 0) > 0 else "r"),
                   ("DII net (₹ Cr)", f"{fiidii.get('dii_net', 0):+,.0f}", "", "g" if fiidii.get("dii_net", 0) > 0 else "r")])

    elif view == "Deals":
        if DEALS_STALE:
            c_warn(f"Today's bulk/block deals are not published yet. Showing last available: {DEALS_DATE}.")
        if deals is None or deals.empty:
            c_note("Bulk/block deals could not be loaded. Try after 6-7 PM IST.")
        else:
            is_buy = deals.Buy_Sell.astype(str).str.upper().str.startswith("B")
            chips([("Bulk deals", f"{int((deals.Deal_Type == 'Bulk').sum())}", "", ""),
                   ("Block deals", f"{int((deals.Deal_Type == 'Block').sum())}", "", ""),
                   ("Total buy", f"₹{deals[is_buy].Value_Cr.sum():,.0f} Cr", "", "g"),
                   ("Total sell", f"₹{deals[~is_buy].Value_Cr.sum():,.0f} Cr", "", "r")])
            dcfg = {"Value_Cr": st.column_config.NumberColumn("Value", format="₹%.2f Cr"),
                    "Qty": st.column_config.NumberColumn(format="%d"),
                    "Price": st.column_config.NumberColumn(format="₹%.2f")}
            st.markdown('<div class="sec">Largest buys</div>', unsafe_allow_html=True)
            show_df(A.deals_table(deals[is_buy], limit=15), hide_index=True, width="stretch", column_config=dcfg)
            st.markdown('<div class="sec">Largest sells</div>', unsafe_allow_html=True)
            show_df(A.deals_table(deals[~is_buy], limit=15), hide_index=True, width="stretch", column_config=dcfg)
        if insider is not None and not insider.empty:
            st.markdown('<div class="sec">Insider / promoter trades (7 days)</div>', unsafe_allow_html=True)
            if True:
                show_df(insider.head(100), hide_index=True, width="stretch",
                        column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                       "Qty": st.column_config.NumberColumn(format="%d")})

    else:
        _track_record()


MIN_LOG_DAYS = 15       # sessions of current-engine signals needed before the replay means anything


def _track_record():
    d_s = str(pd.Timestamp(asof).date())
    lg = E.load_signal_log()
    cur_days = 0
    try:
        if not lg.empty and "ver" in lg.columns:
            cur_days = int(lg[lg["ver"].astype(str) == E.SCORE_VERSION]["run_date"].nunique())
    except Exception:
        cur_days = 0
    if cur_days < MIN_LOG_DAYS:
        c_warn(f"Track record is still building: {cur_days} of {MIN_LOG_DAYS} sessions logged with the current "
                   f"engine ({E.SCORE_VERSION}). Treat the numbers below as a preview, not evidence.")
    od = get_outcome_table(d_s, True, hist, nifty_df)
    note = f"Signals from the current engine ({E.SCORE_VERSION})."
    if od is None or od.empty:
        c_note("No signals from the current engine have a replay yet.")
        if not st.checkbox("Also show older-engine signals (different rules, not comparable)", value=False, key="old_ver"):
            return
        od = get_outcome_table(d_s, False, hist, nifty_df)
        note = "Older-engine signals: generated under different rules, so they say little about today's screens."
    if od is None or od.empty:
        c_note("No logged signals to replay yet.")
        return
    sm = E.outcome_summary(od)
    st.markdown(f'<div class="hint">{esc(note)}</div>', unsafe_allow_html=True)
    if not sm.get("sample_ok"):
        c_warn(f"Only {sm['closed']} closed trades so far - win rate and expectancy are not reliable below 30.")
    chips([
        ("Win rate (closed)", f"{sm.get('win_rate_closed', 0):.1f}%", f"{sm['t1']} T1 · {sm['sl']} SL · {sm['time']} time-exit", ""),
        ("Expectancy per trade", f"{sm.get('expectancy_pct', 0):+.2f}%", f"{sm.get('expectancy_r', float('nan')):+.2f}R after costs", ""),
        ("Average win / loss", f"{sm.get('avg_win', 0):+.1f}% / -{sm.get('avg_loss', 0):.1f}%",
         f"profit factor {sm.get('profit_factor', float('nan')):.2f}", ""),
        ("Open positions", f"{sm['open']}", f"mark-to-market {sm.get('open_mtm_avg', 0):+.2f}%", ""),
        ("Alpha vs Nifty", f"{sm.get('avg_alpha', float('nan')):+.2f}%", "per closed trade", ""),
    ])
    st.caption(f"{sm['signals']} signal ideas on {sm['symbols']} stocks · entry triggered {sm['triggered']} · "
               f"no entry {sm['no_entry']} (fill rate {sm['fill_rate']}%) · waiting {sm['pending']}. "
               "Replay needs the entry to trigger, fills gaps at the open, checks the stop first, and deducts costs. "
               "Past results are not a guarantee.")


# --------------------------------------------------------------------------- run
if nav == "Stock" and st.session_state.get("_pending"):
    st.session_state["stock_sel"] = st.session_state.pop("_pending")      # shown on the page, not in a popup
with up_slot:
    _fortnight_panel()
if nav == "Screens":
    page_screens(bar_extra)
elif nav == "Sectors":
    page_sectors(bar_extra)
elif nav == "Stock":
    page_stock(bar_extra)
elif nav == "News":
    page_news(bar_extra)
else:
    page_market(bar_extra)

st.markdown('<div class="sec">Method and limits</div>', unsafe_allow_html=True)
if True:
    st.markdown(f"""
- **Signal**: Accumulation needs score {E.ACC_MIN_SCORE}+ (Strong {E.STRONG_MIN_SCORE}+), net buy flow 12%+, delivery 1.25x+ and every
  quality gate. At most {E.MAX_SIGNALS_MIN}-{E.MAX_SIGNALS_MAX} signals a day; in a bearish market the bar rises by {E.BEAR_EXTRA} and Strong is off.
- **Trade plan**: stop = the wider of the structure break and 2 ATR (never tighter than {E.PLAN_MIN_RISK_PCT}%), no plan if risk is above
  {E.PLAN_MAX_RISK_PCT:.0f}%. Targets 1.5R / 2.5R / 4R. Net R:R includes {E.PLAN_COST_PCT}% costs and {E.PLAN_SL_SLIP_PCT}% stop slippage and must be {E.PLAN_MIN_RR_NET}+.
- **Momentum (10D)** screens only list stocks priced at ₹{MOM_MIN_PRICE:,.0f}+ with 10-day average turnover of ₹{MOM_MIN_TURNOVER_CR:,.0f} Cr+.
  The Activity Score is a simple blend of delivery %, volume, 10D return and consistency.
- **Not validated**: these thresholds and the Activity Score were chosen by judgement and have **not been back-tested**.
  The Track record page is the first real test; it needs {MIN_LOG_DAYS}+ sessions of current-engine signals and 30+ closed trades to mean anything.
- **Valid until** skips weekends and the NSE holidays in `nse_holidays.py` / `data/holidays.csv`.
""")

st.caption("Source: NSE bhavcopy, bulk/block deals, FII/DII, Yahoo Nifty (end of day). " + DISCLAIMER)
st.caption(f"Smart Money Terminal v{__version__} · data as of {asof:%d %b %Y}")

_pending = st.session_state.pop("_pending", None)
if _pending:
    detail_dialog(_pending)
