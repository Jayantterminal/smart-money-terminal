"""
app.py - Smart Money Terminal (v15: clean preset-screen UI)

Design rules
  * no sidebar, no filter forms: every screen is a ready list, one tap away
  * one fixed, readable table per list (9-10 columns); everything else lives in the stock detail
  * the full data of a stock is one expander away, never mixed into the first view
  * read-only app: only daily_job.py writes the signal log
"""
import html
import hmac
import os

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import engine as E
import alt_data as A
import market as M

st.set_page_config(page_title="Smart Money Terminal", page_icon="📈", layout="wide",
                   initial_sidebar_state="collapsed")


# --------------------------------------------------------------------------- password gate
def _password_gate():
    pw = os.environ.get("APP_PASSWORD", "")
    if not pw:
        try:
            pw = str(st.secrets.get("APP_PASSWORD", ""))
        except Exception:
            pw = ""
    if not pw or st.session_state.get("_auth_ok"):
        return
    entered = st.text_input("Password", type="password")
    if entered and hmac.compare_digest(entered.encode(), pw.encode()):
        st.session_state["_auth_ok"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    st.stop()


_password_gate()

# --------------------------------------------------------------------------- style
st.markdown("""
<style>
:root{--org:#f97316;--org-l:#fff1e0;--org-m:#fed7aa;--line:#f3d3b0;--mut:#4b4b4b}
.stApp,[data-testid="stAppViewContainer"],[data-testid="stHeader"]{background:#ffffff!important}
.stApp, .stApp p, .stApp span, .stApp label, .stApp div, .stApp li, .stApp h1, .stApp h2, .stApp h3,
.stApp h4, .stMarkdown, [data-testid="stCaptionContainer"]{color:#000000}
#MainMenu, footer {visibility:hidden}
.block-container{padding:4.2rem 2.2rem 3rem 2.2rem!important;max-width:100%!important;width:100%!important}
.topbar{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap;margin:0 0 4px 0}
.brand{font-size:1.6rem;font-weight:800;color:#000;letter-spacing:.3px}
.brand b{color:var(--org)}
.meta{color:var(--mut);font-size:.84rem}
.chips{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:8px 0 16px}
.chip{background:var(--org-l);border:1px solid var(--line);border-radius:14px;padding:12px 16px}
.chip .l{color:var(--mut);font-size:.7rem;text-transform:uppercase;letter-spacing:.7px}
.chip .v{color:#000;font-size:1.15rem;font-weight:700;margin-top:2px}
.chip .d{color:var(--mut);font-size:.8rem;margin-top:1px}
.g{color:#15803d!important}.r{color:#dc2626!important}.y{color:#c2410c!important}
.sec{font-size:1.1rem;font-weight:700;color:#000;margin:18px 0 4px 0;border-left:4px solid var(--org);padding-left:10px}
.hint{color:var(--mut);font-size:.88rem;margin:0 0 8px 0}
.why{background:var(--org-l);border-left:4px solid var(--org);padding:9px 14px;margin:6px 0;border-radius:8px;
 color:#000;font-size:.92rem}
.dh{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px}
.dsym{font-size:1.6rem;font-weight:800;color:#000}
.dsec{color:var(--mut);font-size:.92rem}
.pill{padding:3px 11px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#000;font-size:.75rem;font-weight:600}
.pill.g{border-color:#86efac;background:#f0fdf4}.pill.y{border-color:var(--org-m);background:var(--org-l)}
.pill.r{border-color:#fca5a5;background:#fef2f2}
[class*="st-key-card_"]{border:1px solid var(--line);border-radius:18px;padding:18px 22px;
 background:#ffffff;box-shadow:0 1px 4px rgba(249,115,22,.10);margin-bottom:8px;transition:all .15s}
[class*="st-key-card_"]:hover{border-color:var(--org);background:var(--org-l)}
[class*="st-key-card_"] button{width:100%;border-radius:12px;border:1px solid var(--org);background:var(--org-m);color:#000;font-weight:600}
[class*="st-key-card_"] button:hover{background:var(--org);color:#000;border-color:var(--org)}
.ct{font-size:1.1rem;font-weight:700;color:#000;margin-bottom:6px}
.cd{color:var(--mut);font-size:.93rem;line-height:1.4;margin-bottom:12px}
.cn{color:#000;font-size:.88rem;font-weight:600}
.stButton>button,.stDownloadButton>button{background:var(--org-m);color:#000;border:1px solid var(--org);border-radius:10px;font-weight:600}
.stButton>button:hover,.stDownloadButton>button:hover{background:var(--org);color:#000;border-color:var(--org)}
[data-testid="stExpander"]{background:#fff;border:1px solid var(--line);border-radius:12px}
[data-testid="stExpander"] summary{background:var(--org-l);border-radius:12px}
div[data-baseweb="select"]>div,div[data-baseweb="input"]>div{background:#fff!important;border-color:var(--line)!important;color:#000!important}
[data-testid="stSegmentedControl"] button,[data-testid="stPills"] button{color:#000}
[data-testid="stSegmentedControl"] button[aria-checked="true"],[data-testid="stPills"] button[aria-checked="true"]{background:var(--org-m)!important;border-color:var(--org)!important;color:#000!important}
[data-testid="stDialog"] div[role="dialog"]{background:#fff;color:#000}
[data-testid="stAlert"]{color:#000}

/* ---- one consistent theme for every widget (white / light orange / black text) ---- */
::placeholder{color:#6b6b6b!important;opacity:1!important}
[data-baseweb="select"]>div,[data-baseweb="input"]>div,[data-baseweb="base-input"],
[data-testid="stSelectbox"] div[data-baseweb="select"]>div{background:#ffffff!important;border:1px solid var(--line)!important;color:#000!important}
[data-baseweb="select"] *,[data-baseweb="input"] input{color:#000!important;-webkit-text-fill-color:#000!important}
[data-baseweb="select"] svg{fill:#000!important}
[data-baseweb="popover"],[data-baseweb="popover"]>div,[data-baseweb="menu"],[data-baseweb="menu"] ul,
ul[role="listbox"]{background:#ffffff!important;color:#000!important;border-radius:10px}
li[role="option"],li[role="option"] *{background:#ffffff!important;color:#000!important}
li[role="option"]:hover,li[role="option"][aria-selected="true"]{background:var(--org-l)!important}
[data-testid="stBaseButton-segmented_control"],[data-testid="stBaseButton-pills"]{
 background:#ffffff!important;color:#000!important;border:1px solid var(--line)!important;font-weight:600}
[data-testid="stBaseButton-segmented_controlActive"],[data-testid="stBaseButton-pillsActive"]{
 background:var(--org-m)!important;color:#000!important;border:1px solid var(--org)!important;font-weight:700}
[data-testid="stBaseButton-segmented_control"]:hover,[data-testid="stBaseButton-pills"]:hover{background:var(--org-l)!important}
[data-testid^="stBaseButton"] p,[data-testid^="stBaseButton"] span{color:#000!important}
[data-testid="stButtonGroup"]{background:transparent!important}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:12px;overflow:hidden}
[data-testid="stDialog"] div[role="dialog"],[data-testid="stModal"] div[role="dialog"]{background:#ffffff!important;color:#000!important}
[data-testid="stAlert"] *{color:#000!important}
[data-testid="stCheckbox"] *,[data-testid="stRadio"] *{color:#000!important}
[data-testid="stTooltipContent"]{background:#ffffff!important;color:#000!important;border:1px solid var(--line)}

/* ---- Streamlit >= 1.5x (react-aria widgets) ---- */
button[data-variant="segmented_control"],button[data-variant="pills"]{
 background:#ffffff!important;color:#000!important;border:1px solid var(--line)!important;font-weight:600}
button[data-variant="segmented_control"][data-selected="true"],button[data-variant="pills"][data-selected="true"],
button[data-variant="segmented_control"][aria-checked="true"],button[data-variant="pills"][aria-checked="true"]{
 background:var(--org-m)!important;color:#000!important;border:1px solid var(--org)!important;font-weight:700}
button[data-variant="segmented_control"]:hover,button[data-variant="pills"]:hover{background:var(--org-l)!important}
button[data-variant] *{color:#000!important}
.react-aria-ComboBox [role="group"],[data-testid="stSelectbox"] [role="group"]{
 background:#ffffff!important;border:1px solid var(--line)!important;border-radius:10px!important}
.react-aria-ComboBox input,[data-testid="stSelectbox"] input{background:#ffffff!important;color:#000!important;-webkit-text-fill-color:#000!important}
.react-aria-ComboBox button,[data-testid="stSelectbox"] button{background:transparent!important;color:#000!important}
.react-aria-ComboBox svg,[data-testid="stSelectbox"] svg{fill:#000!important;color:#000!important}
.react-aria-Popover,.react-aria-ListBox,[role="listbox"],[role="listbox"] [role="option"]{
 background:#ffffff!important;color:#000!important}
[role="listbox"] [role="option"] *{color:#000!important}
[role="option"][data-focused="true"],[role="option"][data-hovered="true"],[role="option"]:hover{background:var(--org-l)!important}
</style>
""", unsafe_allow_html=True)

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


# --------------------------------------------------------------------------- data
@st.cache_data(ttl=3600, show_spinner=False)
def nifty_daily():
    try:
        return M.fetch_index("^NSEI", "2y")
    except Exception:
        return pd.DataFrame(columns=["Date", "Close"])


@st.cache_data(ttl=3600, show_spinner=False)
def get_outcome_table(asof_s, current_only, _hist):
    nf = nifty_daily()
    return E.outcome_dashboard(_hist, nifty=nf if nf is not None and not nf.empty else None,
                               current_only=current_only)


@st.cache_data(ttl=1800, show_spinner="Loading NSE data (first load takes ~15 sec)...")
def load():
    hist, info = E.fetch_history(65)
    empty = (hist, pd.DataFrame(), info, E.now_ist(), pd.DataFrame(), None, pd.DataFrame(), {}, {},
             pd.DataFrame(), {}, pd.DataFrame())
    if hist.empty:
        return empty
    asof = pd.Timestamp(hist.Date.max())
    nifty_df = nifty_daily()
    nifty_snap = M.snapshot(nifty_df[nifty_df["Date"] <= asof] if not nifty_df.empty else nifty_df)
    sector_map = E.fetch_sector_map()
    scr = E.compute_screener(hist, (), MIN_TURNOVER_CR, sector_map)
    bh10 = E.compute_10d_bhavcopy(hist, sector_map)
    deals = pd.DataFrame(); insider = pd.DataFrame(); fiidii = None; breadth = {}
    outcomes = pd.DataFrame(); stats = {}
    if not scr.empty:
        try: deals = A.fetch_bulk_block_deals()
        except Exception: deals = pd.DataFrame()
        try: scr = A.enrich_screener(scr, hist, deals, nifty_df)
        except Exception: pass
        ls = E.load_long_stats()
        try: scr = E.merge_long_stats(scr, ls)
        except Exception: pass
        stats = dict(scr.attrs.get("stats", {}))
        try: fiidii = A.fetch_fiidii()
        except Exception: fiidii = None
        try: insider = A.fetch_insider_trades(days_back=7)
        except Exception: insider = pd.DataFrame()
        try: breadth = E.market_breadth(hist, scr, nifty_df, ls)
        except Exception: breadth = {}
        try:
            outcomes = E.signal_outcomes(hist)
            scr = E.reentry_stats(scr, asof, outcomes)      # read-only: only daily_job.py writes the log
        except Exception:
            scr["Reentry"] = "First time"
            scr["Appearances_120D"] = 1
            scr["Days_Since_First"] = 0
    return hist, scr, info, E.now_ist(), deals, fiidii, insider, breadth, nifty_snap, outcomes, stats, bh10


hist, scr, info, fetched, deals, fiidii, insider, breadth, nifty_snap, outcomes, stats, bh10 = load()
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

asof = hist.Date.max()
ALL_SYMS = sorted(scr.Symbol.tolist())
pool = scr                                  # one universe: all liquid NSE stocks (>= 5 Cr/day)
DEALS_STALE = bool(stats.get("deals_stale", False))
DEALS_DATE = stats.get("deals_date")
ACC = ["Strong Accumulation", "Accumulation"]
FRESH = list(E.FRESH_SET)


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

# --------------------------------------------------------------------------- header
try:
    _age = (pd.Timestamp(E.now_ist()).tz_localize(None).normalize() - pd.Timestamp(asof).normalize()).days
except Exception:
    _age = 0
_healthy = info.get("errors", 0) <= 2 and float(info.get("delivery_cov", 0) or 0) >= 85 and _age <= 4

h1, h2 = st.columns([6, 1])
with h1:
    st.markdown(f'<div class="topbar"><div class="brand">Smart<b>Money</b></div>'
                f'<div class="meta">Data as of {asof:%d %b %Y} (end of day) · fetched {fetched:%d %b, %I:%M %p} IST</div></div>',
                unsafe_allow_html=True)
with h2:
    if st.button("Refresh", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

regime = stats.get("regime", "-")       # the regime the signals were actually built with
chip_items = [("Market regime", regime, "Used by the signal engine",
               "g" if regime == "Bullish" else "r" if regime == "Bearish" else "y")]
if nifty_snap:
    chip_items.append(("Nifty 50", f"{nifty_snap['price']:,.0f}", f"{nifty_snap.get('chg_1d', 0):+.2f}% today",
                       "g" if nifty_snap.get("chg_1d", 0) >= 0 else "r"))
if breadth:
    b50 = breadth.get("breadth_pct_50", 0) or 0
    chip_items.append(("Stocks above 50 DMA", f"{b50:.0f}%", f"20 DMA: {breadth.get('breadth_pct_20', 0):.0f}%",
                       "g" if b50 >= 55 else "r" if b50 < 40 else "y"))
chip_items.append(("Data", "Healthy" if _healthy else "Check",
                   f"{info.get('days', 0)} sessions · delivery {info.get('delivery_cov', 0)}%",
                   "g" if _healthy else "r"))
chips(chip_items)

_notes = []
if info.get("errors"):
    _notes.append(f"{info['errors']} day(s) of NSE data failed to download - refresh to retry.")
if info.get("days", 0) < 40:
    _notes.append(f"Only {info['days']} sessions loaded - 3-month comparisons are weak.")
if DEALS_STALE:
    _notes.append(f"Bulk/block deals are not today's (last: {DEALS_DATE}).")
try:
    if scr.Deliv_Per_1M.gt(100).any():
        _notes.append(f"{int(scr.Deliv_Per_1M.gt(100).sum())} stocks show delivery above 100% - source looks suspicious.")
    if "Has_Split_Adjust" in scr.columns and 0 < int(scr.Has_Split_Adjust.sum()) < 200:
        _notes.append(f"{int(scr.Has_Split_Adjust.sum())} stocks had a recent split/bonus (auto-adjusted).")
except Exception:
    pass
_n_excl = int(stats.get("excluded_non_eq", 0)) if isinstance(stats, dict) else 0
if _n_excl:
    _notes.append(f"{_n_excl} BE / trade-to-trade stocks excluded (their delivery % is forced).")
if info.get("invalid", 0):
    _notes.append(f"{info['invalid']} invalid bhavcopy rows dropped.")
if _notes:
    with st.expander(f"Data notes ({len(_notes)})"):
        for n_ in _notes:
            st.markdown(f"- {n_}")

# --------------------------------------------------------------------------- stock table + detail plumbing
ESTAT = {"In zone": "In zone", "Above zone (wait)": "Above zone", "Below zone": "Below zone"}
BUY_COLS = ["Symbol", "Price", "Chg_Pct", "Score", "Signal", "Entry_Zone", "Entry_Status", "SL", "T1", "Sector"]
BUY_CFG = {
    "Symbol": st.column_config.TextColumn("Symbol", pinned=True),
    "Price": st.column_config.NumberColumn("Price", format="₹%.2f"),
    "Chg_Pct": st.column_config.NumberColumn("Chg %", format="%+.2f%%"),
    "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
    "Signal": st.column_config.TextColumn("Signal"),
    "Entry_Zone": st.column_config.TextColumn("Entry zone"),
    "Entry_Status": st.column_config.TextColumn("Price vs zone"),
    "SL": st.column_config.NumberColumn("Stop loss", format="₹%.2f"),
    "T1": st.column_config.NumberColumn("Target 1", format="₹%.2f"),
    "Sector": st.column_config.TextColumn("Sector"),
}
MOM_COLS = ["Symbol", "Price", "Ret_1D", "Ret_5D", "Ret_10D", "Vol_vs_Avg", "Delivery_Pct", "Activity_Score", "Sector"]
MOM_CFG = {
    "Symbol": st.column_config.TextColumn("Symbol", pinned=True),
    "Price": st.column_config.NumberColumn("Price", format="₹%.2f"),
    "Ret_1D": st.column_config.NumberColumn("1D %", format="%+.2f%%"),
    "Ret_5D": st.column_config.NumberColumn("5D %", format="%+.2f%%"),
    "Ret_10D": st.column_config.NumberColumn("10D %", format="%+.2f%%"),
    "Vol_vs_Avg": st.column_config.NumberColumn("Volume vs avg", format="%.2fx"),
    "Delivery_Pct": st.column_config.NumberColumn("Delivery %", format="%.1f%%"),
    "Activity_Score": st.column_config.ProgressColumn("Activity", min_value=0, max_value=100, format="%.0f"),
    "Sector": st.column_config.TextColumn("Sector"),
}


def _pick(key, syms):
    """Row tapped -> remember the symbol and reset every table's selection (so the same row can be reopened)."""
    ev = st.session_state.get(key)
    try:
        rows = ev["selection"]["rows"]
    except Exception:
        try:
            rows = ev.selection.rows
        except Exception:
            rows = []
    if rows:
        st.session_state["_pending"] = syms[rows[0]]
        st.session_state["_nonce"] = st.session_state.get("_nonce", 0) + 1


def stock_table(d, name, cols, cfg, height=520):
    view = d.copy()
    if "Entry_Status" in view.columns:
        view["Entry_Status"] = view.Entry_Status.map(ESTAT).fillna(view.Entry_Status)
    cols = [c for c in cols if c in view.columns]
    key = f"tbl_{name}_{st.session_state.get('_nonce', 0)}"
    syms = tuple(view.Symbol)
    st.dataframe(view[cols], hide_index=True, width="stretch", height=height, column_config=cfg,
                 on_select=lambda k=key, s=syms: _pick(k, s), selection_mode="single-row", key=key)
    st.caption("Tap a row to open the stock.")


def _fmt(v, f, dash="-"):
    try:
        return f.format(v) if pd.notna(v) else dash
    except Exception:
        return dash


def render_detail(sym, k):
    m = scr[scr.Symbol == sym]
    if m.empty:
        st.info(f"{sym} is not in the screener universe (below the liquidity filter or excluded).")
        return
    r = m.iloc[0]
    g = E.symbol_view(hist, sym).tail(80)

    def G(name, default=None):
        return r[name] if name in r.index and pd.notna(r[name]) else default

    sig = str(G("Signal", "-"))
    scls = "g" if sig in ACC else "r" if sig == "Distribution" else "y"
    st.markdown(f'<div class="dh"><span class="dsym">{esc(sym)}</span><span class="dsec">{esc(G("Sector", ""))}</span>'
                f'<span class="pill {scls}">{esc(sig)}</span><span class="pill">{esc(G("Priority", ""))}</span></div>',
                unsafe_allow_html=True)
    if G("Is_New_Listing", False):
        st.warning(f"Recently listed - only {len(g)} sessions of history, so 1M vs 3M comparisons are weak.")
    if G("Has_Split_Adjust", False):
        st.warning("Split/bonus detected - prices and quantities are auto-adjusted. Verify ratios.")
    if G("Wide_Range", False):
        st.warning(f"30-day range is very wide ({G('Range_Pct', 0):.1f}%) - no trade plan is issued for such stocks.")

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
        st.caption(f"Net reward:risk to T1 after costs: {_fmt(G('RR_Net'), '{:.2f}')}  ·  "
                   f"idea valid until {G('Valid_Until', '-')}  ·  time-stop after {int(G('Time_Stop_Days', 15))} sessions.")
    else:
        st.info(f"No valid trade plan: {G('Plan_Fail', 'plan rules not met')}")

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
                          annotation_position="right", row=1, col=1)
    colors = np.where((g.CLOSE_PRICE >= g.PREV_CLOSE).values, "#22c55e", "#ef4444")
    fig.add_trace(go.Bar(x=g.Date, y=g.DELIV_PER, marker_color=colors), row=2, col=1)
    fig.add_hline(y=r.Deliv_Per_3M, line_dash="dash", line_color="#94a3b8", row=2, col=1)
    fig.update_layout(height=560, template="plotly_white", font=dict(color="#000000"), showlegend=False, xaxis_rangeslider_visible=False,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      margin=dict(l=10, r=70, t=30, b=10))
    st.plotly_chart(fig, width="stretch", key=f"{k}_price")

    with st.expander("Full delivery data"):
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
            n_ = 14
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
            st.dataframe(tbl[["Date", "Close", "Chg_%", "Deliv_Qty", "DoD_Qty_%", "Deliv_%", "DoD_Deliv_%"]],
                         hide_index=True, width="stretch", height=420,
                         column_config={"Close": st.column_config.NumberColumn(format="₹%.2f"),
                                        "Chg_%": st.column_config.NumberColumn("Chg %", format="%+.2f%%"),
                                        "Deliv_Qty": st.column_config.NumberColumn("Deliv qty", format="%d"),
                                        "DoD_Qty_%": st.column_config.NumberColumn("Qty vs prev day", format="%+.1f%%"),
                                        "Deliv_%": st.column_config.NumberColumn("Deliv %", format="%.2f%%"),
                                        "DoD_Deliv_%": st.column_config.NumberColumn("Deliv % chg", format="%+.2f")})
        except Exception as ex:
            st.warning(f"Session table error: {ex}")
        try:
            wf = E.weekly_flows(g, 12)
            fig2 = go.Figure(go.Bar(x=[d.strftime("%d %b") for d, _ in wf], y=[f for _, f in wf],
                                    marker_color=["#22c55e" if f > 0 else "#ef4444" for _, f in wf]))
            fig2.update_layout(height=260, template="plotly_white", font=dict(color="#000000"), margin=dict(l=10, r=10, t=40, b=10),
                               paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                               title="Weekly net delivery buying (12 weeks)")
            st.plotly_chart(fig2, width="stretch", key=f"{k}_wk")
        except Exception:
            pass
        rh = E.reentry_history(sym, limit=30, outcomes=outcomes)
        if not rh.empty:
            st.markdown("**Earlier signals on this stock**")
            st.dataframe(rh, hide_index=True, width="stretch",
                         column_config={"Price": st.column_config.NumberColumn(format="₹%.2f"),
                                        "Entry": st.column_config.NumberColumn(format="₹%.2f"),
                                        "SL": st.column_config.NumberColumn(format="₹%.2f"),
                                        "SL_Hit": st.column_config.CheckboxColumn("SL hit later?")})
        dsub = deals[deals.Symbol == sym] if deals is not None and not deals.empty and not DEALS_STALE else pd.DataFrame()
        if not dsub.empty:
            st.markdown("**Bulk / block deals today**")
            st.dataframe(A.deals_table(dsub, limit=50), hide_index=True, width="stretch",
                         column_config={"Value_Cr": st.column_config.NumberColumn("Value", format="₹%.2f Cr"),
                                        "Qty": st.column_config.NumberColumn(format="%d"),
                                        "Price": st.column_config.NumberColumn(format="₹%.2f")})
        isub = insider[insider.Symbol == sym] if insider is not None and not insider.empty else pd.DataFrame()
        if not isub.empty:
            st.markdown("**Insider / promoter trades (7 days)**")
            st.dataframe(isub, hide_index=True, width="stretch",
                         column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                        "Qty": st.column_config.NumberColumn(format="%d")})


@st.dialog("Stock", width="large")
def detail_dialog(sym):
    render_detail(sym, "dlg")


# --------------------------------------------------------------------------- navigation
def _search_cb():
    v = st.session_state.get("search_box")
    if v:
        st.session_state["_pending"] = v
        st.session_state["search_box"] = None


st.selectbox("Search", ALL_SYMS, index=None, placeholder="Search any stock (e.g. TCS)", key="search_box",
             on_change=_search_cb, label_visibility="collapsed")
nav = st.segmented_control("Navigation", ["Screens", "Sectors", "Stock", "Market"], default="Screens",
                           key="nav", label_visibility="collapsed") or "Screens"


# --------------------------------------------------------------------------- Screens
def _flag(df, col):
    return df[col].fillna(False).astype(bool) if col in df.columns else pd.Series(False, index=df.index)


def page_screens():
    good_sectors = set()
    try:
        sr = E.sector_rotation(pool)
        if sr is not None and not sr.empty:
            good_sectors = set(sr[sr.Quadrant.isin(["Leading", "Improving"])].Sector)
    except Exception:
        pass

    def bulk_buy(p):
        return p.Bulk_Flag.astype(str).str.contains("Buy", na=False) if "Bulk_Flag" in p.columns \
            else pd.Series(False, index=p.index)

    mq = bh10[(bh10.Price >= 100) & (bh10.Turnover_10D_Cr >= 10)] if not bh10.empty else bh10
    # category -> (key, title, description, filter, sort column, source)
    CATS = {
        "Buy ready": [
            ("actionable", "Actionable Today", "Valid trade plan, price inside the entry zone, accumulation confirmed.",
             lambda p: p[_flag(p, "Actionable")], "Score", "scr"),
            ("strong", "Strong Accumulation", "Score 80+ with every quality gate passed. The strictest list.",
             lambda p: p[p.Signal == "Strong Accumulation"], "Score", "scr"),
            ("fresh", "Fresh Delivery Spike", "Delivery jumped in the last few days - new institutional activity.",
             lambda p: p[p.Fresh.isin(FRESH)], "Last5_X", "scr"),
            ("sectors", "Leading Sectors", "Accumulation stocks from Leading or Improving sectors only.",
             lambda p: p[p.Signal.isin(ACC) & p.Sector.isin(good_sectors)], "Score", "scr"),
            ("reentry", "Re-entry Setups", "Signalled before, went quiet, and delivery buying has returned.",
             lambda p: p[p.Signal.isin(ACC) & p.Reentry.astype(str).str.contains("Second|SL hit", na=False)], "Score", "scr"),
            ("bulk", "Bulk / Block Buyers", "Accumulation stocks with a bulk or block BUY today.",
             lambda p: p[p.Signal.isin(ACC) & bulk_buy(p)], "Score", "scr"),
            ("allacc", "All Accumulation", "Every Accumulation and Strong Accumulation signal.",
             lambda p: p[p.Signal.isin(ACC)], "Score", "scr"),
        ],
        "Momentum (10D)": [
            ("volsurge", "Volume Surge", "Latest volume at least 1.5x the 10-day average, on an up day.",
             lambda p: p[(p.Vol_vs_Avg >= 1.5) & (p.Ret_1D > 0)], "Vol_vs_Avg", "mom"),
            ("deliv", "Rising Delivery", "Delivery above 40% and higher than its own 10-day average.",
             lambda p: p[(p.Delivery_Pct >= 40) & (p.Delivery_Trend > 0)], "Delivery_Pct", "mom"),
            ("climbers", "Steady Climbers", "Up 5%+ in 10 days with at least 6 up sessions.",
             lambda p: p[(p.Ret_10D >= 5) & (p.Positive_Days >= 6)], "Ret_10D", "mom"),
            ("activity", "Top Activity Score", "Highest combined delivery, volume and trend score.",
             lambda p: p[p.Activity_Score >= 60], "Activity_Score", "mom"),
        ],
        "Avoid / wait": [
            ("extended", "Extended - Wait for Pullback", "Accumulation signal, but price is already above the entry zone.",
             lambda p: p[p.Signal.isin(ACC) & (p.Entry_Status == "Above zone (wait)")], "Score", "scr"),
            ("dist", "Distribution", "Net selling by delivery. Avoid fresh buys.",
             lambda p: p[p.Signal == "Distribution"], "Net_Flow_1M", "scr"),
        ],
    }
    SRC = {"scr": pool, "mom": mq}
    LOOKUP = {k: (t, d, fn, srt, src) for items in CATS.values() for (k, t, d, fn, srt, src) in items}

    if "screen" not in st.session_state:
        st.session_state.screen = None

    def _open(k):
        st.session_state.screen = k

    def _count(fn, src):
        try:
            return len(fn(SRC[src]))
        except Exception:
            return 0

    screen = st.session_state.screen
    if screen is None or screen not in LOOKUP:
        cat = st.pills("Category", list(CATS), default="Buy ready", key="cat", label_visibility="collapsed") or "Buy ready"
        st.caption(f"{len(pool):,} liquid stocks scanned · data as of {asof:%d %b %Y}")
        items = CATS[cat]
        for i in range(0, len(items), 2):
            cols = st.columns(2)
            for col, (k, title, desc, fn, _srt, src) in zip(cols, items[i:i + 2]):
                with col:
                    with st.container(key=f"card_{k}"):
                        st.markdown(f'<div class="ct">{esc(title)}</div><div class="cd">{esc(desc)}</div>'
                                    f'<div class="cn">{_count(fn, src)} {"stock" if _count(fn, src) == 1 else "stocks"}</div>', unsafe_allow_html=True)
                        st.button("View stocks →", key=f"open_{k}", on_click=_open, args=(k,), use_container_width=True)
        return

    title, desc, fn, srt, src = LOOKUP[screen]
    st.button("← All screens", key="back", on_click=_open, args=(None,))
    d = fn(SRC[src])
    if srt in d.columns:
        d = d.sort_values(srt, ascending=False)
    st.markdown(f'<div class="sec">{esc(title)}</div><div class="hint">{esc(desc)} · {len(d)} stocks · {asof:%d %b %Y}</div>',
                unsafe_allow_html=True)
    if d.empty:
        st.info("No stock matches today. Strict screens are often empty - that is normal.")
        return
    if src == "scr":
        stock_table(d, "scr_" + screen, BUY_COLS, BUY_CFG)
    else:
        stock_table(d, "mom_" + screen, MOM_COLS, MOM_CFG)
    st.download_button("Download CSV", d.to_csv(index=False).encode(), f"{screen}_{asof:%Y%m%d}.csv", "text/csv")


# --------------------------------------------------------------------------- Sectors
def page_sectors():
    try:
        sec = E.sector_rotation(pool)
    except Exception as ex:
        sec = pd.DataFrame(); st.error(f"Sector error: {ex}")
    if sec is None or sec.empty:
        st.warning("Sector data is not available.")
        return
    qc = sec.groupby("Quadrant").size().to_dict()
    chips([(q, f"{int(qc.get(q, 0))} sectors", "", {"Leading": "g", "Improving": "g", "Weakening": "y", "Lagging": "r"}[q])
           for q in ["Leading", "Improving", "Weakening", "Lagging"]])
    st.markdown('<div class="hint">Net buy flow (x) and its change vs the previous two months (y). '
                'Leading and Improving sectors are where institutions are adding.</div>', unsafe_allow_html=True)
    QCOL = {"Leading": "#22c55e", "Improving": "#f97316", "Weakening": "#f59e0b", "Lagging": "#ef4444"}
    try:
        xs = sec.Flow_1M.replace([np.inf, -np.inf], np.nan).dropna()
        ys = sec.Flow_Chg.replace([np.inf, -np.inf], np.nan).dropna()
        px_ = max(abs(xs.min()), abs(xs.max())) * 1.15 + 5
        py_ = max(abs(ys.min()), abs(ys.max())) * 1.15 + 3
        fig = go.Figure()
        for qn, col in QCOL.items():
            s = sec[sec.Quadrant == qn]
            if s.empty:
                continue
            fig.add_trace(go.Scatter(
                x=s.Flow_1M, y=s.Flow_Chg, mode="markers+text", text=s.Sector, textposition="top center",
                textfont=dict(size=10), name=qn,
                marker=dict(size=np.clip(s.Stocks * 1.2 + 12, 14, 40), color=col, opacity=0.85,
                            line=dict(color="#ffffff", width=1.5)),
                hovertemplate="<b>%{text}</b><br>Flow 1M: %{x:+.1f}%<br>Change vs prior 2M: %{y:+.1f} pts<extra></extra>"))
        fig.add_vline(x=0, line_color="#9ca3af"); fig.add_hline(y=0, line_color="#9ca3af")
        fig.update_layout(height=440, template="plotly_white", font=dict(color="#000000"), margin=dict(l=10, r=10, t=10, b=10),
                          paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                          xaxis=dict(title="Net buy flow, 1M (%)", range=[-px_, px_]),
                          yaxis=dict(title="Change vs prior 2M (pts)", range=[-py_, py_]),
                          legend=dict(orientation="h", y=-0.18, x=0.5, xanchor="center"))
        st.plotly_chart(fig, width="stretch", key="sec_chart")
    except Exception as ex:
        st.warning(f"Chart unavailable: {ex}")

    show = [c for c in ["Sector", "Quadrant", "Flow_1M", "Flow_Chg", "Acc_Pct", "Stocks", "Ret_1M"] if c in sec.columns]
    sv = sec.sort_values("Flow_Chg", ascending=False).reset_index(drop=True)
    cfg = {"Sector": st.column_config.TextColumn("Sector", pinned=True),
           "Quadrant": st.column_config.TextColumn("Quadrant"),
           "Flow_1M": st.column_config.NumberColumn("Net flow 1M", format="%+.1f%%"),
           "Flow_Chg": st.column_config.NumberColumn("Change", format="%+.1f pts"),
           "Acc_Pct": st.column_config.ProgressColumn("Accumulating", min_value=0, max_value=100, format="%d%%"),
           "Stocks": st.column_config.NumberColumn("Stocks", format="%d"),
           "Ret_1M": st.column_config.NumberColumn("1M return", format="%+.1f%%")}
    ev = st.dataframe(sv[show], hide_index=True, width="stretch", height=min(520, 40 + 35 * len(sv)),
                      on_select="rerun", selection_mode="single-row", key="sec_tbl", column_config=cfg)
    st.caption("Tap a sector to list its stocks.")
    if ev.selection.rows:
        chosen = sv.iloc[ev.selection.rows[0]].Sector
        sd = pool[pool.Sector == chosen].sort_values(["Score", "Deliv_Qty_X"], ascending=False)
        st.markdown(f'<div class="sec">{esc(chosen)} · {len(sd)} stocks</div>', unsafe_allow_html=True)
        stock_table(sd, "sec", BUY_COLS, BUY_CFG, height=420)


# --------------------------------------------------------------------------- Stock
def page_stock():
    default = 0
    try:
        top = pool[pool.Signal.isin(ACC)].sort_values("Score", ascending=False).Symbol
        if len(top):
            default = ALL_SYMS.index(top.iloc[0])
    except Exception:
        pass
    sym = st.selectbox("Stock", ALL_SYMS, index=default, label_visibility="collapsed", key="stock_pick")
    render_detail(sym, "tab")


# --------------------------------------------------------------------------- Market
def page_market():
    view = st.segmented_control("Market view", ["Breadth", "Deals", "Track record"], default="Breadth",
                                key="mkt", label_visibility="collapsed") or "Breadth"
    if view == "Breadth":
        if not breadth:
            st.error("Breadth could not be computed. Refresh and try again.")
            return
        p200 = breadth.get("breadth_pct_200")
        chips([
            ("Nifty trend", str(breadth.get("nifty_trend", "-")), f"source: {breadth.get('nifty_source', '-')}", ""),
            ("Above 20 DMA", f"{breadth.get('breadth_pct_20', 0):.0f}%",
             f"{breadth.get('above_20dma', 0)} of {breadth.get('total_20', 0)}", "g" if breadth.get("breadth_pct_20", 0) > 50 else "r"),
            ("Above 50 DMA", f"{breadth.get('breadth_pct_50', 0):.0f}%",
             f"{breadth.get('above_50dma', 0)} of {breadth.get('total_50', 0)}", "g" if breadth.get("breadth_pct_50", 0) > 50 else "r"),
            ("Above 200 DMA", "N/A" if p200 is None else f"{p200:.0f}%",
             "needs 200 sessions" if p200 is None else f"{breadth.get('above_200dma', 0)} of {breadth.get('total_200', 0)}",
             "" if p200 is None else "g" if p200 > 50 else "r"),
            ("Advances / declines", f"{breadth.get('advances', 0)} / {breadth.get('declines', 0)}", "today", ""),
        ])
        pct50 = breadth.get("breadth_pct_50", 0) or 0
        msg = ("Strong breadth - 70%+ of stocks are above their 50 DMA." if pct50 >= 70 else
               "Neutral to mildly bullish - be selective." if pct50 >= 50 else
               "Cautious - fewer than half of stocks are above their 50 DMA; keep position size small." if pct50 >= 30 else
               "Weak breadth - fewer than 30% of stocks are above their 50 DMA.")
        (st.success if pct50 >= 70 else st.info if pct50 >= 50 else st.warning if pct50 >= 30 else st.error)(msg)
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
            st.warning(f"Today's bulk/block deals are not published yet. Showing last available: {DEALS_DATE}.")
        if deals is None or deals.empty:
            st.info("Bulk/block deals could not be loaded. Try after 6-7 PM IST.")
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
            st.dataframe(A.deals_table(deals[is_buy], limit=15), hide_index=True, width="stretch", column_config=dcfg)
            st.markdown('<div class="sec">Largest sells</div>', unsafe_allow_html=True)
            st.dataframe(A.deals_table(deals[~is_buy], limit=15), hide_index=True, width="stretch", column_config=dcfg)
        if insider is not None and not insider.empty:
            with st.expander("Insider / promoter trades (7 days)"):
                st.dataframe(insider.head(100), hide_index=True, width="stretch",
                             column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                            "Qty": st.column_config.NumberColumn(format="%d")})

    else:
        d_s = str(pd.Timestamp(asof).date())
        od = get_outcome_table(d_s, True, hist)
        note = f"Signals from the current engine ({E.SCORE_VERSION})."
        if od is None or od.empty:
            od = get_outcome_table(d_s, False, hist)
            note = ("No signals from the current engine version are logged yet, so this shows older-version signals. "
                    "They were generated under different rules and are not comparable with today's screens.")
        if od is None or od.empty:
            st.info("No logged signals to replay yet.")
            return
        sm = E.outcome_summary(od)
        st.markdown(f'<div class="hint">{esc(note)}</div>', unsafe_allow_html=True)
        if not sm.get("sample_ok"):
            st.warning(f"Only {sm['closed']} closed trades so far - win rate and expectancy are not reliable below 30.")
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


{"Screens": page_screens, "Sectors": page_sectors, "Stock": page_stock,
 "Market": page_market}[nav]()

st.caption("Source: NSE bhavcopy, bulk/block deals, FII/DII, Yahoo Nifty (end of day). Analysis tool only, not investment advice.")

_pending = st.session_state.pop("_pending", None)
if _pending:
    detail_dialog(_pending)
