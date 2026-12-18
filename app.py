"""
app.py - Smart Money Terminal (v11)
Fixes over v10:
  - Streamlit number formats like "%+.2f %" (invalid) -> "%+.2f%%"
  - Plotly hover "%%" showed two percent signs
  - re-entry / outcomes / signal log moved INSIDE the cached load() (was re-running + re-writing
    the CSV on every click)
  - Breadth KPIs use the right per-DMA totals
  - Min-turnover slider can't go below the 5 Cr engine filter (was a dead control)
  - Position sizing capped at available capital
  - `info` / `q` variables no longer shadowed
  - Re-entry history shows real SL-hit flag
"""
import hashlib

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import engine as E
import alt_data as A
import market as M

st.set_page_config(page_title="Smart Money Terminal", page_icon="📈", layout="wide")


def _password_gate():
    """If APP_PASSWORD (env or st.secrets) is set, nothing renders until it is entered."""
    import hmac
    import os
    pw = os.environ.get("APP_PASSWORD", "")
    if not pw:
        try:
            pw = str(st.secrets.get("APP_PASSWORD", ""))
        except Exception:
            pw = ""
    if not pw or st.session_state.get("_auth_ok"):
        return
    entered = st.text_input("🔒 Password", type="password")
    if entered and hmac.compare_digest(entered.encode(), pw.encode()):
        st.session_state["_auth_ok"] = True
        st.rerun()
    elif entered:
        st.error("Galat password.")
    st.stop()


_password_gate()

st.markdown("""
<style>
.block-container{padding-top:1rem;max-width:1500px}
.topbar{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;
 padding:12px 18px;border-radius:12px;background:linear-gradient(90deg,#0f172a,#1e293b);
 border:1px solid #334155;margin-bottom:14px}
.brand{font-size:1.35rem;font-weight:800;color:#f8fafc;letter-spacing:.5px}
.brand span{color:#22c55e}
.meta{color:#94a3b8;font-size:.82rem}
.kpi{background:#0f172a;border:1px solid #334155;border-radius:12px;padding:12px 16px;height:100%}
.kpi .l{color:#94a3b8;font-size:.72rem;text-transform:uppercase;letter-spacing:.8px}
.kpi .v{color:#f8fafc;font-size:1.2rem;font-weight:700}
.kpi .d{font-size:.8rem;font-weight:600;color:#94a3b8}
.g{color:#22c55e!important}.r{color:#ef4444!important}.y{color:#f59e0b!important}
.why{background:#0f172a;border-left:3px solid #22c55e;padding:8px 14px;margin:5px 0;
 border-radius:6px;color:#e2e8f0;font-size:.9rem}
.st-key-kpis button{width:100%;height:92px;border-radius:12px;border:1px solid #334155;
 background:#0f172a;white-space:pre-line;line-height:1.35}
.st-key-kpis button p{font-size:.95rem;font-weight:600}
.st-key-kpis button:hover{border-color:#22c55e}

.primary-nav{background:#0b1220;border:1px solid #334155;border-radius:14px;padding:8px 10px;margin:0 0 16px 0;}
.primary-nav-label{font-size:.72rem;color:#94a3b8;text-transform:uppercase;letter-spacing:1px;margin:0 0 6px 2px;}
.section-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:6px 0 12px;}
.section-head h2{margin:0;font-size:1.45rem;}
.badge{padding:4px 9px;border-radius:999px;background:#1e293b;border:1px solid #334155;color:#cbd5e1;font-size:.75rem;}
</style>
""", unsafe_allow_html=True)

MIN_TURNOVER_CR = 5.0   # engine-level liquidity filter (same as daily_job.py)


def kpi(col, label, value, sub="", cls=""):
    col.markdown(f'<div class="kpi"><div class="l">{label}</div><div class="v {cls}">{value}</div>'
                 f'<div class="d">{sub}</div></div>', unsafe_allow_html=True)


@st.cache_data(ttl=3600, show_spinner=False)
def get_outcome_table(asof_s, current_only, _hist):
    """Cached: the replay is heavy and must not re-run on every widget click."""
    try:
        nf = M.fetch_index("^NSEI", "2y")
    except Exception:
        nf = None
    return E.outcome_dashboard(_hist, nifty=nf, current_only=current_only)


@st.cache_data(ttl=1800, show_spinner="Downloading NSE delivery + deals data (first load ~15 sec)...")
def load():
    hist, info = E.fetch_history(65)
    if hist.empty:
        return hist, pd.DataFrame(), info, E.now_ist(), pd.DataFrame(), None, pd.DataFrame(), {}, {}, \
            pd.DataFrame(), {}, pd.DataFrame()
    asof = pd.Timestamp(hist.Date.max())
    nifty_df = M.fetch_index("^NSEI", "2y")
    nifty_snap = M.snapshot(nifty_df[nifty_df["Date"] <= asof] if not nifty_df.empty else nifty_df)  # same session as bhavcopy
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
        stats = dict(scr.attrs.get("stats", {}))          # read BEFORE any further merge
        try: fiidii = A.fetch_fiidii()
        except Exception: fiidii = None
        try: insider = A.fetch_insider_trades(days_back=7)
        except Exception: insider = pd.DataFrame()
        try: breadth = E.market_breadth(hist, scr, nifty_df, ls)
        except Exception: breadth = {}
        # re-entry: previous days' log only -> then log today's accumulation signals (once per load)
        try:
            outcomes = E.signal_outcomes(hist)
            scr = E.reentry_stats(scr, asof, outcomes)   # read-only: ONLY daily_job.py writes the signal log
        except Exception:
            scr["Reentry"] = "🆕 First time"
            scr["Appearances_120D"] = 1
            scr["Days_Since_First"] = 0
    return hist, scr, info, E.now_ist(), deals, fiidii, insider, breadth, nifty_snap, outcomes, stats, bh10


hist, scr, info, fetched, deals, fiidii, insider, breadth, nifty_snap, outcomes, stats, bh10 = load()
if hist.empty or scr.empty:
    st.error("NSE data could not be loaded. NSE may be blocking this server. "
             f"Network errors: {info['errors']}. Refresh after a few minutes.")
    st.stop()
if "Ret_3M" not in scr.columns:
    st.cache_data.clear()
    st.error("engine.py purana version hai. Naye files upload karo.")
    st.stop()

asof = hist.Date.max()

ALL_SYMS = sorted(scr.Symbol.tolist())
if not scr.empty:
    def _priority(r):
        if bool(r.get("Wide_Range",False)) or str(r.get("Entry_Status",""))=="Above zone (wait)": return "WATCH / EXTENDED"
        if str(r.get("Signal",""))=="Strong Accumulation" and str(r.get("Buying_Status",""))=="Continuing": return "HIGH PRIORITY"
        if str(r.get("Signal",""))=="Accumulation": return "RESEARCH"
        if str(r.get("Signal",""))=="Distribution": return "AVOID / REVIEW"
        return "WATCH"
    scr["Priority"] = scr.apply(_priority, axis=1)
NEW_LISTINGS = sorted(scr[scr.Is_New_Listing].Symbol.tolist()) if "Is_New_Listing" in scr.columns else []
DEALS_STALE = bool(stats.get("deals_stale", False))
DEALS_DATE = stats.get("deals_date")

STAGES = ["Base (not moved)", "Early move", "Rally on", "Extended (already ran)"]
SETUPS = ["In range (base)", "Breakout", "Trending / wide", "Breakdown"]
BUYS = ["Continuing", "Just started", "Fading", "Not buying"]
SIGNALS = ["Strong Accumulation", "Accumulation", "Neutral", "Distribution", "Low volume (ignore)", "Insufficient data"]
FRESH = list(E.FRESH_SET)
FRESH_SEL = ["All fresh"] + FRESH
REENTRY_OPTS = ["🆕 First time", "🔁 Second chance", "🔁 Repeat", "🔁 SL hit earlier"]
ESTAT = {"In zone": "🟢 In zone", "Above zone (wait)": "🟡 Above zone", "Below zone": "🔴 Below zone"}
FICON = {"Spike today": "🔥 Spike today", "Spike (last 3D)": "⚡ Spike (last 3D)",
         "Building (5D)": "🔵 Building (5D)", "None": "-"}
BICON = {"Continuing": "🟢 Continuing", "Just started": "🔵 Just started",
         "Fading": "🟡 Fading", "Not buying": "⚪ Not buying"}
QICON = {"Leading": "🟢 Leading", "Improving": "🔵 Improving", "Weakening": "🟡 Weakening", "Lagging": "🔴 Lagging"}
QCOL = {"Leading": "#22c55e", "Improving": "#3b82f6", "Weakening": "#f59e0b", "Lagging": "#ef4444"}

with st.sidebar:
    st.markdown("### ⚙️ Controls")
    if st.button("🔄 Refresh data now"):
        st.cache_data.clear()
        st.rerun()
    universe = st.radio("Universe", ["My watchlist", "All liquid NSE stocks"], index=1)
    min_turn = st.slider("Min avg turnover (₹ Cr/day)", int(MIN_TURNOVER_CR), 100, int(MIN_TURNOVER_CR))
    extras = st.multiselect("Add stocks to My watchlist", ALL_SYMS, placeholder="Type symbol...")

    st.markdown("---")
    st.markdown("### 🔔 Telegram Alerts")
    with st.expander("Setup (ek baar karo)", expanded=False):
        st.markdown("""
**1.** Telegram → **@BotFather** → `/newbot` → token
**2.** Telegram → **@userinfobot** → chat_id
**3.** Apne bot ko `/start` bhejo (zaroori!)
**4.** GitHub Secrets me daalo (auto alert ke liye)
        """)
    env_tok, env_chat = A.telegram_creds_from_env()
    if env_tok and env_chat:
        st.success("✅ GitHub Secrets me token mila")
    tg_token = st.text_input("Bot Token", value=st.session_state.get("tg_token", ""), type="password")
    tg_chat  = st.text_input("Chat ID",   value=st.session_state.get("tg_chat", ""))
    if st.button("💾 Save token"):
        st.session_state["tg_token"] = tg_token
        st.session_state["tg_chat"]  = tg_chat
        st.success("Saved for this session.")
    st.caption("Source: NSE bhavcopy + bulk/block + FII/DII + Yahoo Nifty (EOD). "
               "Analysis tool only, not investment advice.")

st.markdown(f"""
<div class="topbar">
 <div class="brand">SMART<span>MONEY</span> TERMINAL</div>
 <div class="meta">Data as of <b>{asof:%d %b %Y}</b> (EOD) &nbsp;|&nbsp;
 Fetched <b>{fetched:%d %b %Y, %I:%M %p} IST</b> &nbsp;|&nbsp; Sessions: <b>{info['days']}</b>
 &nbsp;|&nbsp; Deliv coverage: <b>{info.get('delivery_cov','-')}%</b>
 &nbsp;|&nbsp; {breadth.get('nifty_trend','')}</div>
</div>""", unsafe_allow_html=True)
if info["errors"]:
    st.warning(f"{info['errors']} din ka NSE data corrupt/download-fail hua - Refresh karke dekho.")

if fiidii or breadth or nifty_snap:
    c1, c2, c3, c4 = st.columns(4)
    if fiidii:
        fnet = fiidii.get("fii_net", 0); dnet = fiidii.get("dii_net", 0)
        kpi(c1, "FII net (₹ Cr)", f"{fnet:+,.0f}",
            f"Buy {fiidii.get('fii_buy',0):,.0f} | Sell {fiidii.get('fii_sell',0):,.0f}",
            "g" if fnet > 0 else "r")
        kpi(c2, "DII net (₹ Cr)", f"{dnet:+,.0f}",
            f"Buy {fiidii.get('dii_buy',0):,.0f} | Sell {fiidii.get('dii_sell',0):,.0f}",
            "g" if dnet > 0 else "r")
    else:
        kpi(c1, "FII net", "-", "NSE API blocked")
        kpi(c2, "DII net", "-", "NSE API blocked")

    if nifty_snap:
        kpi(c3, "Nifty 50", f"₹{nifty_snap['price']:,.2f}",
            f"{nifty_snap.get('chg_1d',0):+.2f}% today  |  {nifty_snap.get('trend','-')}")
        kpi(c4, "Breadth (% >50DMA)", f"{breadth.get('breadth_pct_50','-')}%",
            f"20DMA: {breadth.get('breadth_pct_20','-')}%")
    elif breadth:
        kpi(c3, "Nifty trend", breadth.get("nifty_trend", "-"),
            f"Source: {breadth.get('nifty_source','-')}")
        kpi(c4, "Breadth (% >50DMA)", f"{breadth.get('breadth_pct_50','-')}%",
            f"20DMA: {breadth.get('breadth_pct_20','-')}%")

# Market regime + data health
regime_score=0
if nifty_snap:
    regime_score += 1 if nifty_snap.get("price",0) > (nifty_snap.get("dma20") or 10**99) else -1
    regime_score += 1 if nifty_snap.get("price",0) > (nifty_snap.get("dma50") or 10**99) else -1
    regime_score += 1 if nifty_snap.get("price",0) > (nifty_snap.get("dma200") or 10**99) else -1
if breadth: regime_score += 1 if breadth.get("breadth_pct_50",0)>=55 else -1
if fiidii: regime_score += 1 if fiidii.get("fii_net",0)>0 else -1
regime="Bullish" if regime_score>=3 else "Bearish" if regime_score<=-2 else "Neutral / Selective"
rc1,rc2,rc3,rc4=st.columns(4)
kpi(rc1,"Market Regime",regime,"Nifty + breadth + FII/DII", "g" if regime=="Bullish" else "r" if regime=="Bearish" else "y")
kpi(rc2,"Bhavcopy",f"{asof:%d %b %Y}",f"{info.get('days',0)} sessions | delivery {info.get('delivery_cov',0)}%")
kpi(rc3,"Data Health","Healthy" if info.get("errors",0)<=2 else "Check",f"Missing {info.get('missing',0)} | Errors {info.get('errors',0)}")
kpi(rc4,"10D Universe",f"{len(bh10):,}","Before liquidity/price filters")

if DEALS_STALE:
    st.info(f"ℹ️ Bulk/block deals aaj ke nahi (last: {DEALS_DATE}). NSE ne abhi publish nahi kiya.")

_warn = []
if info.get("days", 0) < 40:
    _warn.append(f"Sirf {info['days']} sessions mile — 3M comparison weak ho sakta hai.")
try:
    if scr.Deliv_Per_1M.gt(100).any():
        _warn.append(f"{int(scr.Deliv_Per_1M.gt(100).sum())} stocks me delivery % > 100 — NSE source suspicious.")
    if (scr.Price <= 0).any():
        _warn.append("Kuch stocks ka price 0 hai — bhavcopy row corrupt.")
    if "Has_Split_Adjust" in scr.columns:
        n_split = int(scr.Has_Split_Adjust.sum())
        if 0 < n_split < 200:
            _warn.append(f"{n_split} stocks me recent split/bonus detect hua — prices/qty auto-adjust kiye gaye, "
                         "phir bhi Score/ratios verify karo.")
    if "Wide_Range" in scr.columns and scr.Wide_Range.any():
        n_wr = int(scr.Wide_Range.sum())
        _warn.append(f"{n_wr} stocks me 30D range bahut wide hai (>40%) — targets % based rakhe gaye hain.")
except Exception:
    pass
_n_excl = int(stats.get("excluded_non_eq", 0)) if isinstance(stats, dict) else 0
if _n_excl:
    st.caption(f"ℹ️ {_n_excl} BE/T2T-series (ya EQ↔BE badle) stocks screener se bahar — unka delivery % forced hota hai.")
if info.get("invalid", 0):
    st.caption(f"ℹ️ {info['invalid']} invalid bhavcopy rows (high<low, delivery>volume etc.) drop kiye gaye.")
if _warn:
    st.warning("**Data warnings:**\n- " + "\n- ".join(_warn))

watch_all = set(E.SECTOR_OF) | set(extras)
if universe == "My watchlist":
    pool = scr[scr.Symbol.isin(watch_all)]
else:
    pool = scr[(scr.Avg_Turnover_Cr >= min_turn) | scr.Symbol.isin(extras)]


def render_detail(sym, k):
    r = scr[scr.Symbol == sym].iloc[0]
    g = E.symbol_view(hist, sym).tail(80)
    st.markdown(f"### {sym}  <span style='color:#94a3b8;font-size:.9rem'>{r.Sector}</span>", unsafe_allow_html=True)
    if r.get("Is_New_Listing", False):
        st.warning(f"🆕 **Recently listed** — sirf {len(g)} sessions. 1M vs 3M comparison weak hai.")
    if r.get("Has_Split_Adjust", False):
        st.warning("⚠️ **Split/bonus detect hua hai.** Prices aur qty auto-adjust hain, phir bhi ratios verify karo.")
    if r.get("Wide_Range", False):
        st.warning(f"⚠️ **30D range bahut wide hai ({r.Range_Pct:.1f}%)** — targets (T1/T2/T3) % based rakhe gaye hain "
                   "(10%/20%/35%). Chart pe range ko zoom karke dekho.")

    sc = "g" if r.Score >= 55 else "y" if r.Score >= 35 else "r"
    bc = {"Continuing": "g", "Just started": "g", "Fading": "y", "Not buying": "r"}[r.Buying_Status]
    c = st.columns(6)
    kpi(c[0], "Last price", f"₹{r.Price:,.2f}", f"{r.Chg_Pct:+.2f}% today", "g" if r.Chg_Pct >= 0 else "r")
    kpi(c[1], "Accumulation score", f"{r.Score}/100", r.Signal, sc)
    kpi(c[2], "Buying status", r.Buying_Status, f"{r.Buy_Weeks}/4 weeks net buying", bc)
    kpi(c[3], "Delivered qty 1M÷3M", f"{r.Deliv_Qty_X:.2f}x", f"{r.Deliv_Qty_1M:,} vs {r.Deliv_Qty_3M:,}")
    kpi(c[4], "Delivery % 1M vs prev 2M", f"{r.Deliv_Per_1M:.1f}%", f"was {r.Deliv_Per_3M:.1f}% ({r.Deliv_Per_Chg:+.1f}%)")
    kpi(c[5], "Net buy flow 1M", f"{r.Net_Flow_1M:+.0f}%", f"prev 2M {r.Net_Flow_3M:+.0f}%",
        "g" if r.Net_Flow_1M > 0 else "r")

    c_dod = st.columns(4)
    dodq = r.get("Deliv_Qty_DoD", 0); dodp = r.get("Deliv_Per_DoD", 0); d3r = r.get("Deliv_3D_Ratio", 1.0)
    kpi(c_dod[0], "Deliv qty DoD", f"{dodq:+.0f}%", "Aaj vs kal",
        "g" if dodq > 50 else "r" if dodq < -30 else "")
    kpi(c_dod[1], "Deliv % DoD", f"{dodp:+.2f}%", "Aaj ka delivery % minus kal ka",
        "g" if dodp > 5 else "r" if dodp < -5 else "")
    kpi(c_dod[2], "Deliv 3D ÷ prev 3D", f"{d3r:.2f}x", "Short-term vs medium-term",
        "g" if d3r > 1.5 else "y" if d3r > 1.1 else "r" if d3r < 0.7 else "")
    kpi(c_dod[3], "Fresh activity", FICON.get(r.Fresh, "-"), "Spike detection", "")

    c2 = st.columns(4)
    rs = r.get("RS_1M", np.nan)
    rs_cls = "g" if pd.notna(rs) and rs > 0 else "r"
    kpi(c2[0], "Rel. strength 1M vs Nifty", f"{rs:+.1f}%" if pd.notna(rs) else "-",
        "Outperforming" if pd.notna(rs) and rs > 0 else "Underperforming", rs_cls)
    dv1 = r.get("Deliv_Val_1M_Cr", np.nan); dv3 = r.get("Deliv_Val_3M_Cr", np.nan)
    kpi(c2[1], "Deliv value 1M", f"₹{dv1:,.1f} Cr" if pd.notna(dv1) else "-",
        f"prev 2M ₹{dv3:,.1f} Cr" if pd.notna(dv3) else "split-adjusted stock")
    bk = r.get("Bulk_Flag", "-")
    kpi(c2[2], "Bulk/Block today", bk,
        f"Net ₹{r.get('Bulk_Net_Cr', 0):+,.2f} Cr ({int(r.get('Deals_Today', 0))} deals)",
        "g" if "Buy" in str(bk) else "r" if "Sell" in str(bk) else "")
    rflag = r.get("Reentry", "-")
    kpi(c2[3], "Re-entry status", rflag,
        f"Signal episodes (120D): {int(r.get('Appearances_120D', 1))}",
        "y" if "SL" in str(rflag) else "")

    c3 = st.columns(4)
    to1 = r.get("Turnover_1M_Cr", 0); tox = r.get("Turnover_X", 0)
    tr1 = r.get("Trades_1M_Avg", 0); tpc = r.get("Trades_per_Cr", 0)
    cva = r.get("Close_vs_Avg", 0)
    kpi(c3[0], "Turnover 1M", f"₹{to1:,.1f} Cr", f"{tox:.2f}x vs prev 2M" if tox else "-",
        "g" if tox > 1.1 else "r" if tox < 0.9 else "")
    kpi(c3[1], "Trades/day (1M)", f"{int(tr1):,}", "Average daily trades")
    kpi(c3[2], "Trades per ₹ Cr", f"{tpc:.1f}",
        "Kam = institutional" if 0 < tpc < 500 else ("Zyada = retail" if tpc >= 500 else "-"),
        "g" if 0 < tpc < 500 else "y" if tpc < 2000 else "r")
    kpi(c3[3], "Close vs Avg price", f"{cva:+.2f}%",
        "Buyers end me active" if cva > 0 else "Sellers end me active",
        "g" if cva > 0.2 else "r" if cva < -0.2 else "")

    st.markdown("#### 🧩 Score breakdown")
    scols=st.columns(7)
    score_parts=[("Delivery", "Score_Delivery"),("Delivery %", "Score_DeliveryPct"),("Flow", "Score_Flow"),("Trend", "Score_Trend"),("Setup", "Score_Setup"),("Price strength", "Score_Structure"),("Activity", "Score_Activity")]
    for cc,(lab,key) in zip(scols,score_parts): kpi(cc,lab,f"{int(r.get(key,0))}","points")
    st.markdown("#### Trade plan (range based)")
    c = st.columns(5)
    kpi(c[0], "Price vs Entry zone", f"₹{r.Price:,.2f}  |  ₹{r.Entry_Low:,.2f}–{r.Entry_High:,.2f}",
        f"{ESTAT[r.Entry_Status]} ({r.Entry_Gap:+.1f}% vs entry)")
    kpi(c[1], "Stop loss", f"₹{r.SL:,.2f}", f"-{r.Risk_Pct:.1f}% from entry", "r")
    for i, tk in enumerate(["T1", "T2", "T3"]):
        kpi(c[2 + i], f"Target {i + 1}", f"₹{r[tk]:,.2f}", f"+{(r[tk] / r.Entry - 1) * 100:.1f}% from entry", "g")

    why = [f"Setup: <b>{r.Setup}</b> - 30D range ₹{r.Range_Lo:,.2f} to ₹{r.Range_Hi:,.2f} ({r.Range_Pct}%). {r.Plan_Status}."]
    if r.Stage.startswith("Extended"):
        why.append("Stock pehle hi kaafi chal chuka hai - pullback/retest pe hi socho.")
    elif r.Stage.startswith("Base"):
        why.append("Price abhi 20D low ke paas hai - move shuru hona baki ho sakta hai.")
    why.append(f"1 mahine me delivered qty pichle 2 mahine ke avg se {r.Deliv_Qty_X:.2f}x; "
               f"delivery % {r.Deliv_Per_Chg:+.1f}%.")
    why.append(f"<b>DoD:</b> Aaj delivery qty {dodq:+.0f}% vs kal | Delivery % change {dodp:+.2f}% | "
               f"3D ratio {d3r:.2f}x.")
    why.append(f"Net buy flow {r.Net_Flow_1M:+.0f}% (pichle 2M: {r.Net_Flow_3M:+.0f}%); "
               f"{r.Acc_Days} accumulation din vs {r.Dist_Days} distribution din (last 21).")
    if tox:
        why.append(f"Turnover 1M: ₹{to1:,.1f} Cr ({tox:.2f}x) | Trades/day: {int(tr1):,} | "
                   f"Trades/₹Cr: {tpc:.1f} | Close vs Avg: {cva:+.2f}%.")
    why.append(f"Fresh activity: <b>{FICON[r.Fresh]}</b> | last 5 days: {r.Last5} | "
               f"aaj ki delivered qty 3M avg ka {r.Today_X:.2f}x.")
    if pd.notna(rs):
        why.append(f"RS 1M vs Nifty: <b>{rs:+.1f}%</b> "
                   f"({'outperforming' if rs > 0 else 'underperforming'}).")
    bk_net = r.get("Bulk_Net_Cr", 0)
    if abs(bk_net) > 0.01:
        why.append(f"<b>Bulk/Block today: ₹{bk_net:+,.2f} Cr net</b> ({int(r.get('Deals_Today',0))} deals).")
    if str(rflag).startswith("🔁"):
        why.append(f"<b>Re-entry:</b> {rflag} — history neeche.")
    for w in why:
        st.markdown(f'<div class="why">{w}</div>', unsafe_allow_html=True)

    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.55, 0.22, 0.23],
                        vertical_spacing=0.03, subplot_titles=("Price with plan", "Delivery %", "Delivered quantity"))
    fig.add_trace(go.Candlestick(x=g.Date, open=g.OPEN_PRICE, high=g.HIGH_PRICE, low=g.LOW_PRICE,
                                 close=g.CLOSE_PRICE, name=sym), row=1, col=1)
    fig.add_trace(go.Scatter(x=g.Date, y=g.CLOSE_PRICE.rolling(20).mean(), name="20 DMA",
                             line=dict(color="#f59e0b", width=1.3)), row=1, col=1)
    fig.add_hrect(y0=r.Range_Lo, y1=r.Range_Hi, fillcolor="#38bdf8", opacity=0.07, line_width=0, row=1, col=1)
    for lvl, col, name in [(r.Entry, "#38bdf8", "Entry"), (r.SL, "#ef4444", "SL"), (r.T1, "#22c55e", "T1"),
                           (r.T2, "#22c55e", "T2"), (r.T3, "#22c55e", "T3")]:
        fig.add_hline(y=lvl, line_dash="dot", line_color=col, annotation_text=f"{name} {lvl:,.1f}",
                      annotation_position="right", row=1, col=1)
    colors = np.where((g.CLOSE_PRICE >= g.PREV_CLOSE).values, "#22c55e", "#ef4444")
    fig.add_trace(go.Bar(x=g.Date, y=g.DELIV_PER, marker_color=colors), row=2, col=1)
    fig.add_hline(y=r.Deliv_Per_1M, line_dash="dash", line_color="#38bdf8", row=2, col=1)
    fig.add_hline(y=r.Deliv_Per_3M, line_dash="dash", line_color="#94a3b8", row=2, col=1)
    fig.add_trace(go.Bar(x=g.Date, y=g.DELIV_QTY, marker_color=colors), row=3, col=1)
    fig.add_hline(y=r.Deliv_Qty_3M, line_dash="dash", line_color="#94a3b8", row=3, col=1)
    fig.update_layout(height=760, template="plotly_dark", showlegend=False, xaxis_rangeslider_visible=False,
                      margin=dict(l=10, r=70, t=30, b=10))
    st.plotly_chart(fig, width="stretch", key=f"{k}_price")

    try:
        display_n = 14
        fetch_n = display_n + 1
        last_n = min(fetch_n, len(g))
        tbl = g.tail(last_n).copy()
        tbl["Deliv_Qty"] = pd.to_numeric(tbl["DELIV_QTY"], errors="coerce").fillna(0).astype(int)
        tbl["Deliv_%"] = pd.to_numeric(tbl["DELIV_PER"], errors="coerce").round(2)
        tbl["DoD_Qty_%"] = (tbl["Deliv_Qty"].pct_change(1) * 100).round(1)
        tbl["DoD_Deliv_%"] = tbl["Deliv_%"].diff(1).round(2)
        tbl = tbl.iloc[::-1].reset_index(drop=True)
        tbl["Date"] = pd.to_datetime(tbl["Date"]).dt.strftime("%a, %d %b %Y")
        tbl["Prev_Close"] = pd.to_numeric(tbl["PREV_CLOSE"], errors="coerce").round(2)
        tbl["Close"] = pd.to_numeric(tbl["CLOSE_PRICE"], errors="coerce").round(2)
        tbl["Chg_%"] = ((tbl["Close"] / tbl["Prev_Close"] - 1) * 100).round(2)
        tbl["Total_Qty"] = pd.to_numeric(tbl["TTL_TRD_QNTY"], errors="coerce").fillna(0).astype(int)
        tbl = tbl.head(display_n).reset_index(drop=True)

        try:
            dp_3m = float(pd.to_numeric(g["DELIV_PER"], errors="coerce").tail(63).head(42).mean())
        except Exception:
            dp_3m = 0.0
        try:
            dq_3m = float(pd.to_numeric(g["DELIV_QTY"], errors="coerce").tail(63).head(42).mean())
        except Exception:
            dq_3m = 0.0

        st.markdown(f"#### 📋 Last {display_n} days delivery data (verify)")
        show_cols = ["Date", "Prev_Close", "Close", "Chg_%", "Deliv_Qty", "DoD_Qty_%",
                     "Total_Qty", "Deliv_%", "DoD_Deliv_%"]
        st.dataframe(
            tbl[show_cols], hide_index=True, width="stretch", height=520,
            column_config={
                "Prev_Close": st.column_config.NumberColumn("Prev Close", format="₹%.2f"),
                "Close":      st.column_config.NumberColumn("Close", format="₹%.2f"),
                "Chg_%":      st.column_config.NumberColumn("Chg %", format="%+.2f%%"),
                "Deliv_Qty":  st.column_config.NumberColumn("Deliv Qty", format="%d"),
                "DoD_Qty_%":  st.column_config.NumberColumn("DoD Qty %", format="%+.1f%%"),
                "Total_Qty":  st.column_config.NumberColumn("Total Qty", format="%d"),
                "Deliv_%":    st.column_config.NumberColumn("Deliv %", format="%.2f%%"),
                "DoD_Deliv_%": st.column_config.NumberColumn("DoD Deliv %", format="%+.2f%%"),
            })
        st.caption(f"**Reference averages (previous 2M):**  "
                   f"Deliv Qty: **{int(dq_3m):,}**  |  Deliv %: **{dp_3m:.2f}%**")
    except Exception as ex:
        st.warning(f"Last 14 days table error: {ex}")

    wf = E.weekly_flows(g, 12)
    fig2 = go.Figure(go.Bar(x=[d.strftime("%d %b") for d, _ in wf], y=[f for _, f in wf],
                            marker_color=["#22c55e" if f > 0 else "#ef4444" for _, f in wf]))
    fig2.update_layout(height=280, template="plotly_dark", margin=dict(l=10, r=10, t=40, b=10),
                       title="Weekly net delivery buying - last 12 weeks")
    st.plotly_chart(fig2, width="stretch", key=f"{k}_wk")

    rh = E.reentry_history(sym, limit=30, outcomes=outcomes)
    if not rh.empty:
        st.markdown("#### 🔁 Re-entry history (accumulation signal days)")
        st.dataframe(rh, hide_index=True, width="stretch",
                     column_config={"Price": st.column_config.NumberColumn(format="₹%.2f"),
                                    "Entry": st.column_config.NumberColumn(format="₹%.2f"),
                                    "SL": st.column_config.NumberColumn(format="₹%.2f"),
                                    "SL_Hit": st.column_config.CheckboxColumn("SL hit later?")})

    dsub = deals[deals.Symbol == sym] if deals is not None and not deals.empty and not DEALS_STALE else pd.DataFrame()
    if not dsub.empty:
        st.markdown("#### 📜 Bulk / Block deals (today)")
        st.dataframe(A.deals_table(dsub, limit=50), hide_index=True, width="stretch",
                     column_config={"Value_Cr": st.column_config.NumberColumn("Value", format="₹%.2f Cr"),
                                    "Qty": st.column_config.NumberColumn(format="%d"),
                                    "Price": st.column_config.NumberColumn(format="₹%.2f")})

    isub = insider[insider.Symbol == sym] if insider is not None and not insider.empty else pd.DataFrame()
    if not isub.empty:
        st.markdown("#### 🕵️ Insider / Promoter trades (last 7 days)")
        st.dataframe(isub, hide_index=True, width="stretch",
                     column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                    "Qty": st.column_config.NumberColumn(format="%d")})


@st.dialog("Stock detail", width="large")
def detail_dialog(sym):
    render_detail(sym, "dlg")


TABLE_COLS = ["Priority", "Symbol", "Reentry", "Is_New_Listing", "Price", "Entry_Zone", "Entry_Status", "SL", "T1", "T2", "T3",
              "Score", "Signal", "Fresh", "Last5", "Buying_Status", "Buy_Weeks", "Setup", "Stage",
              "Deliv_Qty_X", "Today_X", "Deliv_Qty_DoD", "Deliv_Per_DoD", "Deliv_3D_Ratio",
              "Deliv_Per_Chg", "Net_Flow_1M", "Dist_200DMA", "From_52W_High", "Deliv_Per_1M", "Deliv_Per_3M",
              "Acc_Days", "Range_Pct", "Wide_Range", "Chg_Pct", "RS_1M", "Deliv_Val_1M_Cr", "Deliv_Val_3M_Cr",
              "Turnover_1M_Cr", "Turnover_X", "Trades_1M_Avg", "Trades_per_Cr", "Close_vs_Avg",
              "Bulk_Flag", "Bulk_Net_Cr", "Deals_Today", "Appearances_120D", "Days_Since_First", "Sector"]
TABLE_CFG = {
    "Priority": st.column_config.TextColumn("Priority"),
    "Symbol": st.column_config.TextColumn("Symbol", pinned=True),
    "Reentry": st.column_config.TextColumn("Re-entry"),
    "Is_New_Listing": st.column_config.CheckboxColumn("🆕 New"),
    "Price": st.column_config.NumberColumn("Price", format="₹%.2f"),
    "Entry_Zone": st.column_config.TextColumn("Entry zone (₹)"),
    "Entry_Status": st.column_config.TextColumn("Price vs zone"),
    "SL": st.column_config.NumberColumn("SL", format="₹%.2f"),
    "T1": st.column_config.NumberColumn("T1", format="₹%.2f"),
    "T2": st.column_config.NumberColumn("T2", format="₹%.2f"),
    "T3": st.column_config.NumberColumn("T3", format="₹%.2f"),
    "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
    "Fresh": st.column_config.TextColumn("Fresh activity"),
    "Last5": st.column_config.TextColumn("Last 5 days"),
    "Buy_Weeks": st.column_config.NumberColumn("Buy weeks /4", format="%d"),
    "Deliv_Qty_X": st.column_config.NumberColumn("Deliv qty 1M÷3M", format="%.2fx"),
    "Today_X": st.column_config.NumberColumn("Today ÷ 3M avg", format="%.2fx"),
    "Deliv_Qty_DoD": st.column_config.NumberColumn("Deliv qty DoD", format="%+.0f%%"),
    "Deliv_Per_DoD": st.column_config.NumberColumn("Deliv % DoD", format="%+.2f%%"),
    "Deliv_3D_Ratio": st.column_config.NumberColumn("Deliv 3D÷prev 3D", format="%.2fx"),
    "Deliv_Per_Chg": st.column_config.NumberColumn("Deliv % Δ 1M−3M", format="%+.1f%%"),
    "Net_Flow_1M": st.column_config.NumberColumn("Net flow 1M", format="%+.0f%%"),
    "Dist_200DMA": st.column_config.NumberColumn("vs 200DMA", format="%+.1f%%"),
    "From_52W_High": st.column_config.NumberColumn("From 52W high", format="%+.1f%%"),
    "Deliv_Per_1M": st.column_config.NumberColumn("Deliv % 1M", format="%.1f%%"),
    "Deliv_Per_3M": st.column_config.NumberColumn("Deliv % prev 2M", format="%.1f%%"),
    "Acc_Days": st.column_config.NumberColumn("Acc days /21", format="%d"),
    "Range_Pct": st.column_config.NumberColumn("30D range", format="%.1f%%"),
    "Wide_Range": st.column_config.CheckboxColumn("⚠️ Wide", help="30D range > 40% - targets % based hain"),
    "Chg_Pct": st.column_config.NumberColumn("Chg %", format="%.2f%%"),
    "RS_1M": st.column_config.NumberColumn("RS vs Nifty 1M", format="%+.1f%%"),
    "Deliv_Val_1M_Cr": st.column_config.NumberColumn("Deliv val 1M", format="₹%.1f Cr"),
    "Deliv_Val_3M_Cr": st.column_config.NumberColumn("Deliv val prev 2M", format="₹%.1f Cr"),
    "Turnover_1M_Cr": st.column_config.NumberColumn("Turnover 1M", format="₹%.1f Cr"),
    "Turnover_X": st.column_config.NumberColumn("Turnover 1M÷3M", format="%.2fx"),
    "Trades_1M_Avg": st.column_config.NumberColumn("Trades/day (1M)", format="%d"),
    "Trades_per_Cr": st.column_config.NumberColumn("Trades/₹Cr", format="%.1f"),
    "Close_vs_Avg": st.column_config.NumberColumn("Close vs Avg %", format="%+.2f%%"),
    "Bulk_Flag": st.column_config.TextColumn("Bulk/Block today"),
    "Bulk_Net_Cr": st.column_config.NumberColumn("Bulk net", format="₹%+.2f Cr"),
    "Deals_Today": st.column_config.NumberColumn("Deals today", format="%d"),
    "Appearances_120D": st.column_config.NumberColumn("Signal episodes /120D", format="%d"),
    "Days_Since_First": st.column_config.NumberColumn("Days since 1st", format="%d"),
}


def stock_table(d, name, height=560):
    view = d.copy()
    view["Entry_Status"] = view.Entry_Status.map(ESTAT)
    view["Buying_Status"] = view.Buying_Status.map(BICON)
    view["Fresh"] = view.Fresh.map(FICON)
    cols = [c for c in TABLE_COLS if c in view.columns]
    sig_hash = hashlib.md5(",".join(view.Symbol).encode()).hexdigest()[:10]
    ev = st.dataframe(view[cols], hide_index=True, width="stretch", height=height,
                      column_config=TABLE_CFG, on_select="rerun", selection_mode="single-row",
                      key=f"tbl_{name}_{sig_hash}")
    rows = ev.selection.rows
    lk = f"last_{name}"
    if not rows:
        st.session_state[lk] = None; return None
    sym = view.iloc[rows[0]].Symbol
    if sym != st.session_state.get(lk):
        st.session_state[lk] = sym; return sym
    return None


st.markdown('<div class="primary-nav"><div class="primary-nav-label">Primary navigation</div></div>', unsafe_allow_html=True)
page = st.radio(
    "Primary navigation",
    ["🔎 Screener", "🔄 Rotation", "📊 10D Bhavcopy", "🎯 Stock Plan", "⚖️ Compare",
     "📜 Bulk/Block", "🌊 Market Breadth", "💰 Position Sizing", "🔔 Telegram"],
    horizontal=True, label_visibility="collapsed", key="primary_nav"
)
open_sym = None

if page == "🔎 Screener":
    QUICK = {
        "strong": ("Strong acc.", pool[pool.Signal == "Strong Accumulation"]),
        "acc":    ("Accumulation", pool[pool.Signal == "Accumulation"]),
        "cont":   ("Buying continuing", pool[pool.Buying_Status == "Continuing"]),
        "fresh":  ("Fresh activity", pool[pool.Fresh.isin(FRESH)].sort_values("Last5_X", ascending=False)),
        "reentry":("🔁 Re-entry", pool[pool.Reentry.astype(str).str.startswith("🔁", na=False)]),
        "dist":   ("Distribution", pool[pool.Signal == "Distribution"]),
    }
    if "quick" not in st.session_state: st.session_state.quick = None

    def set_quick(k):
        st.session_state.quick = None if (k is None or st.session_state.quick == k) else k

    with st.container(key="kpis"):
        kc = st.columns(7)
        kc[0].button(f"Stocks scanned\n{len(pool)}", key="q_all", on_click=set_quick, args=(None,),
                     type="primary" if st.session_state.quick is None else "secondary")
        labels = {"strong":"🟢 Strong acc.","acc":"🟢 Accumulation","cont":"🟢 Buying cont.",
                  "fresh":"⚡ Fresh","reentry":"🔁 Re-entry","dist":"🔴 Distribution"}
        for i, k in enumerate(QUICK, start=1):
            extra = f"  ({int((pool.Fresh=='Spike today').sum())} today)" if k == "fresh" else ""
            kc[i].button(f"{labels[k]}\n{len(QUICK[k][1])}{extra}", key=f"q_{k}", on_click=set_quick, args=(k,),
                         type="primary" if st.session_state.quick == k else "secondary")

    q_search = st.multiselect("🔍 Search stock", ALL_SYMS, placeholder="e.g. BAJAJHFL")

    PRESETS = {"Balanced": (1.2, 3), "Strict": (1.5, 6), "Loose": (1.0, 0), "Custom": None}
    p1, p2 = st.columns([1, 2])
    preset = p1.selectbox("Scan preset", list(PRESETS))
    if PRESETS[preset] is None:
        s1, s2 = p2.columns(2)
        min_x = s1.slider("Min delivery qty × (1M÷3M)", 0.5, 4.0, 1.2, 0.1)
        min_pp = s2.slider("Min delivery % rise", -10, 30, 3)
    else:
        min_x, min_pp = PRESETS[preset]
        p2.info(f"1M delivered qty ≥ **{min_x}x** | 1M delivery % ≥ **+{min_pp}**")

    h1, h2, h3 = st.columns(3)
    only_acc = h1.checkbox("Sirf Accumulation / Strong", value=True)
    hide_ext = h2.checkbox("Extended chhupao", value=True)
    only_bulk = h3.checkbox("Sirf Bulk/Block BUY wale", value=False)

    f = st.columns(4)
    sig = f[0].multiselect("Signal", SIGNALS, placeholder="All")
    stg = f[1].multiselect("Stage", STAGES, placeholder="All")
    setup_sel = f[2].multiselect("Setup", SETUPS, placeholder="All")
    buy_sel = f[3].multiselect("Buying status", BUYS, placeholder="All")

    g2 = st.columns(4)
    sec_sel = g2[0].multiselect("Sector", sorted(pool.Sector.unique()), placeholder="All")
    min_wk = g2[1].slider("Min buying weeks", 0, 4, 0)
    fresh_sel = g2[2].multiselect("Fresh activity", FRESH_SEL, placeholder="All")
    reentry_sel = g2[3].multiselect("Re-entry filter", REENTRY_OPTS, placeholder="All")

    fresh_picks = []
    if fresh_sel:
        fresh_picks = FRESH if "All fresh" in fresh_sel else [x for x in fresh_sel if x in FRESH]
    has_fresh = bool(fresh_picks)

    funnel = [("Universe", len(pool))]
    quick = st.session_state.quick
    if q_search:
        d = scr[scr.Symbol.isin(q_search)]; funnel = [("Search", len(d))]
    elif quick:
        d = QUICK[quick][1]
        st.success(f"Showing: **{QUICK[quick][0]}** - {len(d)} stocks.")
        funnel = []
    else:
        d = pool
        if only_bulk and "Bulk_Flag" in d.columns:
            d = d[d.Bulk_Flag.astype(str).str.contains("Buy", na=False)]
            funnel.append(("Bulk buy only", len(d)))
        if reentry_sel:
            d = d[d.Reentry.isin(reentry_sel)]; funnel.append(("Re-entry", len(d)))
        if has_fresh:
            d = d[d.Fresh.isin(fresh_picks)]; funnel.append(("Fresh", len(d)))
        elif sig:
            d = d[d.Signal.isin(sig)]; funnel.append(("Signal", len(d)))
        elif only_acc:
            d = d[d.Signal.isin(["Strong Accumulation", "Accumulation"])]
            funnel.append(("Acc signal", len(d)))
        if stg:
            d = d[d.Stage.isin(stg)]; funnel.append(("Stage", len(d)))
        elif hide_ext:
            d = d[d.Stage != STAGES[3]]; funnel.append(("Extended hidden", len(d)))
        if not has_fresh:
            d = d[(d.Deliv_Qty_X >= min_x) & (d.Deliv_Per_Chg >= min_pp)]
            funnel.append(("Scan preset", len(d)))
        if setup_sel: d = d[d.Setup.isin(setup_sel)]
        if buy_sel:   d = d[d.Buying_Status.isin(buy_sel)]
        if sec_sel:   d = d[d.Sector.isin(sec_sel)]
        d = d[d.Buy_Weeks >= min_wk]
        funnel.append(("Final", len(d)))
        if has_fresh: d = d.sort_values("Last5_X", ascending=False)
    st.caption(f"{len(d)} stocks | {asof:%d %b %Y}")
    if funnel:
        st.caption("🔻 " + " → ".join(f"{n}: **{c}**" for n, c in funnel))

    open_sym = stock_table(d, "scr") or open_sym
    st.download_button("⬇️ CSV", d.to_csv(index=False).encode(), f"accumulation_{asof:%Y%m%d}.csv", "text/csv")

if page == "🔄 Rotation":
    st.markdown('<div class="section-head"><h2>🔄 Sector Rotation</h2><span class="badge">Money Flow • Momentum • Accumulation</span></div>', unsafe_allow_html=True)
    st.caption("Click a sector below to drill down. The detail view is restricted to the selected sector.")
    try:
        sec = E.sector_rotation(pool)
    except Exception as ex:
        sec = pd.DataFrame(); st.error(f"Sector error: {ex}")
    if sec is None or sec.empty:
        st.warning("Sector data nahi mila.")
    else:
        qc = sec.groupby("Quadrant").size().to_dict() if "Quadrant" in sec.columns else {}
        qf = sec.groupby("Quadrant").Flow_1M.mean().to_dict() if "Quadrant" in sec.columns else {}
        kc = st.columns(4)
        for i, qn_ in enumerate(["Leading", "Improving", "Weakening", "Lagging"]):
            n = int(qc.get(qn_, 0)); fval = qf.get(qn_, 0.0)
            cls = {"Leading": "g", "Improving": "g", "Weakening": "y", "Lagging": "r"}[qn_]
            kpi(kc[i], f"{QICON[qn_]}", f"{n} sectors", f"Avg flow {fval:+.1f}%" if n else "-", cls)

        st.markdown("##### 🧭 Rotation map")
        try:
            xs = sec.Flow_1M.replace([np.inf, -np.inf], np.nan).dropna()
            ys = sec.Flow_Chg.replace([np.inf, -np.inf], np.nan).dropna()
            if not xs.empty and not ys.empty:
                pad_x = max(abs(xs.min()), abs(xs.max())) * 1.15 + 5
                pad_y = max(abs(ys.min()), abs(ys.max())) * 1.15 + 3
                x0, x1 = -pad_x, pad_x; y0, y1 = -pad_y, pad_y
                fig = go.Figure()
                for xA, xB, yA, yB, col, label in [
                    (0, x1, 0, y1, "#22c55e", "LEADING"), (x0, 0, 0, y1, "#3b82f6", "IMPROVING"),
                    (0, x1, y0, 0, "#f59e0b", "WEAKENING"), (x0, 0, y0, 0, "#ef4444", "LAGGING"),
                ]:
                    fig.add_shape(type="rect", x0=xA, x1=xB, y0=yA, y1=yB,
                                  fillcolor=col, opacity=0.055, line_width=0, layer="below")
                    fig.add_annotation(x=(xA+xB)/2, y=yB*0.92, text=label, showarrow=False,
                                       font=dict(size=11, color=col), opacity=0.6)
                for qn, col in QCOL.items():
                    s = sec[sec.Quadrant == qn]
                    if s.empty: continue
                    cc = []
                    for cn in ["Acc_Pct","Stocks","Fresh","Deliv_Qty_X","Ret_1M"]:
                        cc.append(s[cn].values if cn in s.columns else np.zeros(len(s)))
                    fig.add_trace(go.Scatter(
                        x=s.Flow_1M, y=s.Flow_Chg, mode="markers+text", text=s.Sector,
                        textposition="top center", textfont=dict(size=10), name=QICON[qn],
                        marker=dict(size=np.clip(s.Stocks*1.2+12, 14, 44) if "Stocks" in s.columns else 20,
                                    color=col, opacity=0.85, line=dict(color="#0f172a", width=1.5)),
                        customdata=np.stack(cc, axis=1),
                        hovertemplate="<b>%{text}</b><br>Flow 1M: %{x:+.1f}%<br>Δ vs prev 2M: %{y:+.1f} pp<br>"
                                      "Acc: %{customdata[0]}% of %{customdata[1]} stocks<extra></extra>"))
                fig.add_vline(x=0, line_color="#475569"); fig.add_hline(y=0, line_color="#475569")
                fig.update_layout(height=560, template="plotly_dark",
                                  margin=dict(l=10,r=10,t=10,b=10),
                                  xaxis=dict(title="Net buy flow 1M (%)", range=[x0,x1]),
                                  yaxis=dict(title="Δ vs prev 2M (pp)", range=[y0,y1]),
                                  legend=dict(orientation="h", y=-0.15, x=0.5, xanchor="center"))
                st.plotly_chart(fig, width="stretch", key="sec_chart")
        except Exception as ex:
            st.warning(f"Chart: {ex}")

        sv = sec.copy()
        if "Quadrant" in sv.columns: sv["Quadrant"] = sv.Quadrant.map(QICON)
        if "Flow_Chg" in sv.columns: sv = sv.sort_values("Flow_Chg", ascending=False)
        cfg = {"Sector": st.column_config.TextColumn(pinned=True),
               "Acc_Pct": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d%%"),
               "Flow_1M": st.column_config.NumberColumn(format="%+.1f%%"),
               "Flow_Prev": st.column_config.NumberColumn(format="%+.1f%%"),
               "Flow_Chg": st.column_config.NumberColumn(format="%+.1f pp"),
               "Ret_1W": st.column_config.NumberColumn(format="%+.1f%%"),
               "Ret_1M": st.column_config.NumberColumn(format="%+.1f%%"),
               "Ret_3M": st.column_config.NumberColumn(format="%+.1f%%")}
        ev = st.dataframe(sv, hide_index=True, width="stretch",
                          height=min(560, 40 + 35*len(sv)),
                          on_select="rerun", selection_mode="single-row", key="sec_tbl",
                          column_config=cfg)
        if ev.selection.rows:
            chosen = sv.iloc[ev.selection.rows[0]].Sector
            sd = pool[pool.Sector == chosen].sort_values(["Score","Deliv_Qty_X"], ascending=False)
            # Strip display icon if present and keep only selected sector.
            chosen = str(chosen).replace("🟢 ","").replace("🔵 ","").replace("🟡 ","").replace("🔴 ","")
            st.markdown(f"#### {chosen} — {len(sd)} stocks")
            # Sector drill-down: only selected sector appears below.
            top_sector = sd.sort_values(["Score","Deliv_Qty_X"], ascending=False).head(8).Symbol.tolist()
            if top_sector:
                fig2=go.Figure()
                for sym2 in top_sector:
                    gs2=E.symbol_view(hist,sym2).tail(40)
                    if not gs2.empty:
                        base=float(gs2.CLOSE_PRICE.iloc[0])
                        fig2.add_trace(go.Scatter(x=gs2.Date,y=gs2.CLOSE_PRICE/base*100,mode="lines",name=sym2))
                fig2.update_layout(height=430,template="plotly_dark",hovermode="x unified",title=f"{chosen} — selected sector price view (rebased)",yaxis_title="Rebased price",margin=dict(l=10,r=10,t=50,b=10))
                st.plotly_chart(fig2,width="stretch",key="selected_sector_price")
            open_sym = stock_table(sd, "sec", height=420) or open_sym

if page == "📊 10D Bhavcopy":
    st.markdown('<div class="section-head"><h2>📊 10 Days Bhavcopy</h2><span class="badge">Sustained Activity Scanner</span></div>', unsafe_allow_html=True)
    st.caption("Last 10 NSE trading sessions. Default: price ≥ ₹100 and average turnover ≥ ₹10 Cr/day.")
    if bh10.empty:
        st.warning("10D bhavcopy data available nahi hai.")
    else:
        st.info("Default filter sirf quality/liquidity protect karta hai: price ≥ ₹100 aur 10D average turnover ≥ ₹10 Cr. Numeric conditions optional hain.")
        f10=bh10.copy()
        a,b,c,d=st.columns(4)
        min_price=a.number_input("Min Price ₹",1.0,100000.0,100.0,10.0,key="bh10_min_price")
        min_turn=b.number_input("Min avg turnover ₹Cr",0.0,10000.0,10.0,1.0,key="bh10_min_turn")
        min_active=c.number_input("Min active days",0,10,0,1,key="bh10_min_active")
        min_score=d.number_input("Min activity score",0.0,100.0,0.0,5.0,key="bh10_min_score")
        f10=f10[(f10.Price>=min_price)&(f10.Turnover_10D_Cr>=min_turn)&(f10.Active_Days>=min_active)&(f10.Activity_Score>=min_score)].copy()

        st.markdown("#### 🔢 Numeric filters")
        st.caption("Example: Return > 5, Delivery % > 40, Volume / Avg > 1.5x, Turnover > ₹10 Cr. Use only the filters you need.")
        filter_cols=st.columns(4)
        specs=[("10D Return %","Ret_10D",5.0),("Delivery %","Delivery_Pct",40.0),("Volume vs Avg","Vol_vs_Avg",1.5),("Turnover ₹Cr","Turnover_10D_Cr",10.0)]
        active_filters=[]
        for i,(label,col,default) in enumerate(specs):
            use=filter_cols[i].checkbox("Use",value=False,key="use10_"+col)
            op=filter_cols[i].selectbox("Operator",[">",">=","=","<=","<"],index=0,key="op10_"+col)
            val=filter_cols[i].number_input("Value",value=default,key="val10_"+col)
            if use: active_filters.append((col,op,val))
        if active_filters:
            for col,op,val in active_filters:
                if op==">": f10=f10[f10[col]>val]
                elif op==">=": f10=f10[f10[col]>=val]
                elif op=="=": f10=f10[np.isclose(f10[col],val,atol=1e-9)]
                elif op=="<=": f10=f10[f10[col]<=val]
                else: f10=f10[f10[col]<val]
        sec10=st.multiselect("Sector",sorted(bh10.Sector.dropna().unique()),key="bh10_sector")
        if sec10: f10=f10[f10.Sector.isin(sec10)]
        st.success(f"{len(f10):,} stocks match")
        cfg={"Price":st.column_config.NumberColumn(format="₹%.2f"),"Ret_1D":st.column_config.NumberColumn("1D %",format="%+.2f%%"),"Ret_3D":st.column_config.NumberColumn("3D %",format="%+.2f%%"),"Ret_5D":st.column_config.NumberColumn("5D %",format="%+.2f%%"),"Ret_10D":st.column_config.NumberColumn("10D %",format="%+.2f%%"),"Vol_vs_Avg":st.column_config.NumberColumn("Vol / Avg",format="%.2fx"),"Delivery_Pct":st.column_config.NumberColumn("Delivery %",format="%.1f%%"),"Delivery_Trend":st.column_config.NumberColumn("Delivery trend pp",format="%+.1f"),"Turnover_10D_Cr":st.column_config.NumberColumn("Avg turnover",format="₹%.1f Cr"),"Activity_Score":st.column_config.ProgressColumn("Activity score",min_value=0,max_value=100,format="%.1f"),"Avg_Vol_10D":st.column_config.NumberColumn("10D avg volume",format="%.0f"),"Latest_Vol":st.column_config.NumberColumn("Latest volume",format="%.0f"),"Active_Days":st.column_config.NumberColumn("Active days",format="%d")}
        show=["Symbol","Sector","Price","Ret_1D","Ret_3D","Ret_5D","Ret_10D","Avg_Vol_10D","Latest_Vol","Vol_vs_Avg","Delivery_Pct","Delivery_Trend","Turnover_10D_Cr","Activity_Score","Positive_Days","Active_Days","Liquidity"]
        st.dataframe(f10[show],hide_index=True,width="stretch",height=650,column_config=cfg)
        st.download_button("⬇️ Download 10D CSV",f10.to_csv(index=False).encode(),f"bhavcopy_10d_{asof:%Y%m%d}.csv","text/csv",key="download_10d")

if page == "🎯 Stock Plan":
    if NEW_LISTINGS:
        with st.expander(f"🆕 Recently listed ({len(NEW_LISTINGS)})", expanded=False):
            st.markdown(", ".join([f"`{s}`" for s in NEW_LISTINGS]))
    idx = ALL_SYMS.index("BAJAJHFL") if "BAJAJHFL" in ALL_SYMS else 0
    sym = st.selectbox("Stock (type karke search)", ALL_SYMS, index=idx)
    render_detail(sym, "tab")

if page == "⚖️ Compare":
    pick = st.multiselect("Select up to 4 stocks", ALL_SYMS,
                          default=[s for s in ["BAJAJHFL","BAJFINANCE"] if s in ALL_SYMS],
                          max_selections=4)
    if pick:
        fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.07,
                            subplot_titles=("Delivery % (5-day smoothed)", "Cumulative net delivery",
                                            "Price rebased to 100"))
        for s in pick:
            gs = E.symbol_view(hist, s).tail(80)
            up, dn = gs.CLOSE_PRICE > gs.PREV_CLOSE, gs.CLOSE_PRICE < gs.PREV_CLOSE
            net = (gs.DELIV_QTY.where(up,0) - gs.DELIV_QTY.where(dn,0)).cumsum()
            fig.add_trace(go.Scatter(x=gs.Date, y=gs.DELIV_PER.rolling(5).mean(), name=s), row=1, col=1)
            fig.add_trace(go.Scatter(x=gs.Date, y=net, name=s, showlegend=False), row=2, col=1)
            fig.add_trace(go.Scatter(x=gs.Date, y=gs.CLOSE_PRICE/gs.CLOSE_PRICE.iloc[0]*100,
                                     name=s, showlegend=False), row=3, col=1)
        fig.update_layout(height=820, template="plotly_dark", hovermode="x unified",
                          margin=dict(l=10,r=10,t=30,b=10))
        st.plotly_chart(fig, width="stretch", key="cmp_chart")
        cc = [c for c in ["Symbol","Reentry","Price","Entry_Zone","SL","T1","T2","T3","Score","Signal",
                          "Buying_Status","Buy_Weeks","Setup","Stage","Deliv_Qty_X","Deliv_Qty_DoD",
                          "Deliv_Per_DoD","Deliv_3D_Ratio","Deliv_Per_Chg",
                          "Net_Flow_1M","RS_1M","Turnover_1M_Cr","Turnover_X","Trades_per_Cr",
                          "Close_vs_Avg","Bulk_Flag","Bulk_Net_Cr"] if c in scr.columns]
        st.dataframe(scr[scr.Symbol.isin(pick)][cc], hide_index=True, width="stretch")

if page == "📜 Bulk/Block":
    if DEALS_STALE:
        st.warning(f"⚠️ Aaj ke bulk/block deals NSE pe abhi publish nahi hue. Last: {DEALS_DATE}")
    if deals is None or deals.empty:
        st.info("Bulk/block deals NSE se load nahi ho paye. ~6-7 PM IST ke baad try karo.")
    else:
        st.markdown("### 📜 Bulk & Block Deals")
        c1, c2, c3, c4 = st.columns(4)
        nb = int((deals.Deal_Type=="Bulk").sum()); nk = int((deals.Deal_Type=="Block").sum())
        buy_cr = float(deals[deals.Buy_Sell.str.startswith("B")].Value_Cr.sum())
        sell_cr = float(deals[~deals.Buy_Sell.str.startswith("B")].Value_Cr.sum())
        kpi(c1,"Bulk deals",f"{nb}","", ""); kpi(c2,"Block deals",f"{nk}","", "")
        kpi(c3,"Total Buy",f"₹{buy_cr:,.1f} Cr","","g"); kpi(c4,"Total Sell",f"₹{sell_cr:,.1f} Cr","","r")
        st.markdown("---")
        f1,f2,f3 = st.columns(3)
        typ_f = f1.multiselect("Type",["Bulk","Block"],default=["Bulk","Block"])
        side_f = f2.multiselect("Side",["BUY","SELL"],default=["BUY","SELL"])
        min_cr = f3.slider("Min ₹ Cr", 0.0, 100.0, 0.0, 0.5)
        dv = deals[deals.Deal_Type.isin(typ_f) & deals.Buy_Sell.isin(side_f) & (deals.Value_Cr>=min_cr)]
        st.caption(f"{len(dv)} deals match")
        st.dataframe(A.deals_table(dv, limit=500), hide_index=True, width="stretch", height=600,
                     column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                    "Qty": st.column_config.NumberColumn(format="%d"),
                                    "Price": st.column_config.NumberColumn(format="₹%.2f")})

if page == "🌊 Market Breadth":
    st.markdown("### 🌊 Market Breadth + Nifty Trend")
    only_cur = st.toggle(f"Sirf current scoring ({E.SCORE_VERSION}) ke signals", value=True, key="od_cur")
    od = get_outcome_table(str(pd.Timestamp(asof).date()), only_cur, hist)
    if od is not None and not od.empty:
        sm = E.outcome_summary(od)
        st.markdown("#### 📈 Signal Outcome Dashboard")
        st.caption(f"{sm['signals']} signal-ideas ({sm['symbols']} stocks, ek stock ka lagataar repeat = 1 idea) | "
                   f"entry trigger hui: {sm['triggered']} | entry nahi mili: {sm['no_entry']} "
                   f"(fill rate {sm['fill_rate']}%) | entry ka intezaar: {sm['pending']}")
        if not sm.get("sample_ok"):
            st.warning(f"Abhi sirf {sm['closed']} closed trades hain - 30 se kam sample pe win-rate/expectancy "
                       "pe bharosa mat karo.")
        c = st.columns(5)
        kpi(c[0], "Win rate (closed)", f"{sm.get('win_rate_closed', 0):.1f}%",
            f"{sm['t1']} T1 / {sm['sl']} SL / {sm['time']} time-exit")
        kpi(c[1], "Expectancy / trade", f"{sm.get('expectancy_pct', 0):+.2f}%",
            f"{sm.get('expectancy_r', float('nan')):+.2f}R after costs")
        kpi(c[2], "Avg win / loss", f"{sm.get('avg_win', 0):+.1f}% / -{sm.get('avg_loss', 0):.1f}%",
            f"profit factor {sm.get('profit_factor', float('nan')):.2f}")
        kpi(c[3], "Open positions", f"{sm['open']}",
            f"mtm {sm.get('open_mtm_avg', 0):+.2f}% | {sm.get('open_losing', 0)} losing")
        kpi(c[4], "vs Nifty (alpha)", f"{sm.get('avg_alpha', float('nan')):+.2f}%", "avg per closed trade")
        if sm.get("all_triggered_win_pct") is not None:
            st.caption(f"Open losers bhi gino: triggered trades me {sm['all_triggered_win_pct']}% positive, "
                       f"avg {sm['all_triggered_avg']:+.2f}% | T1 ke baad T2 tak {sm.get('t2_of_t1', 0)}%, "
                       f"T3 tak {sm.get('t3_of_t1', 0)}%")
        od["Month"] = pd.to_datetime(od.run_date).dt.strftime("%Y-%m")
        coh = (od[od.status.isin(["SL", "T1", "Time", "Open"])].groupby("Month")
               .agg(Trades=("symbol", "count"), AvgRet=("return_pct", "mean"),
                    Win=("return_pct", lambda x: (x > 0).mean() * 100)).round(2).reset_index())
        if not coh.empty:
            st.dataframe(coh, hide_index=True, width="stretch")
        st.caption("Replay: entry trigger zaroori, gap open pe fill, SL pehle check hota hai, splits adjust, "
                   "costs + SL slippage minus. 15 session ke baad time-exit. Past outcomes guarantee nahi.")
    st.caption("Breadth sirf liquid screener universe pe (illiquid / stale stocks excluded).")
    if not breadth:
        st.error("Breadth data compute nahi ho paya. Refresh karo.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        kpi(c1, "Nifty trend", breadth.get("nifty_trend","-"),
            f"Source: {breadth.get('nifty_source','-')}", "")
        kpi(c2, "Above 20 DMA", f"{breadth.get('above_20dma',0)}/{breadth.get('total_20',0)}",
            f"{breadth.get('breadth_pct_20',0)}%", "g" if breadth.get('breadth_pct_20',0)>50 else "r")
        kpi(c3, "Above 50 DMA", f"{breadth.get('above_50dma',0)}/{breadth.get('total_50',0)}",
            f"{breadth.get('breadth_pct_50',0)}%", "g" if breadth.get('breadth_pct_50',0)>50 else "r")
        p200 = breadth.get("breadth_pct_200")
        if p200 is None:
            kpi(c4, "Above 200 DMA", "N/A", "200 sessions ka data nahi hai")
        else:
            kpi(c4, "Above 200 DMA", f"{breadth.get('above_200dma',0)}/{breadth.get('total_200',0)}",
                f"{p200}%", "g" if p200>50 else "r")

        st.markdown("#### Sentiment interpretation")
        pct50 = breadth.get("breadth_pct_50", 0)
        if pct50 >= 70:
            st.success("🟢 **Strong bullish market** — 70%+ stocks above 50DMA. Risk-on.")
        elif pct50 >= 50:
            st.info("🟡 **Neutral to mildly bullish** — Selective stock picking.")
        elif pct50 >= 30:
            st.warning("🟡 **Cautious** — 30-50% stocks above 50DMA. Position size chhota rakho.")
        else:
            st.error("🔴 **Bearish market** — 70%+ stocks 50DMA ke neeche. Cash me rehna better.")

        adv = breadth.get("advances",0); dec = breadth.get("declines",0)
        st.markdown(f"**Today:** Advances: {adv}  |  Declines: {dec}  |  A/D ratio: {breadth.get('ad_ratio',0)}%")
        if nifty_snap:
            st.markdown(f"**Nifty 50 (Yahoo):** ₹{nifty_snap['price']:,.2f}  |  "
                        f"1D {nifty_snap.get('chg_1d',0):+.2f}%  |  "
                        f"1W {nifty_snap.get('ret_1w') or 0:+.2f}%  |  "
                        f"1M {nifty_snap.get('ret_1m') or 0:+.2f}%  |  "
                        f"3M {nifty_snap.get('ret_3m') or 0:+.2f}%")
            st.markdown(f"20DMA ₹{nifty_snap.get('dma20','-')}  |  "
                        f"50DMA ₹{nifty_snap.get('dma50','-')}  |  "
                        f"200DMA ₹{nifty_snap.get('dma200','-')}  |  "
                        f"From 52W high: {nifty_snap.get('from_52w_high','-')}%")

        if insider is not None and not insider.empty:
            st.markdown("---")
            st.markdown("### 🕵️ Insider / Promoter Trades (last 7 days)")
            filt = insider.copy()
            filt["Buy_Sell"] = filt["Buy_Sell"].astype(str).str.upper()
            f1, f2 = st.columns(2)
            sym_f = f1.multiselect("Symbol", sorted(filt.Symbol.unique()), placeholder="All")
            side_f = f2.multiselect("Side", ["BUY","SELL"], default=["BUY","SELL"])
            if sym_f: filt = filt[filt.Symbol.isin(sym_f)]
            if side_f: filt = filt[filt.Buy_Sell.isin(side_f)]
            st.dataframe(filt.head(500), hide_index=True, width="stretch",
                         column_config={"Value_Cr": st.column_config.NumberColumn(format="₹%.2f Cr"),
                                        "Qty": st.column_config.NumberColumn(format="%d")})
        else:
            st.info("Insider trading data aaj available nahi hai.")

if page == "💰 Position Sizing":
    st.markdown("### 💰 Position Sizing Calculator")
    st.caption("Capital + Risk % + Entry + SL → kitne shares kharido, max loss kitna.")
    c1, c2, c3 = st.columns(3)
    capital = c1.number_input("Total capital (₹)", 1000, 100_000_000, 100_000, 1000)
    risk_pct = c2.slider("Risk per trade (%)", 0.25, 5.0, 1.0, 0.25)
    use_stock = c3.checkbox("Screener se stock pick karo", value=True)
    p1, p2, p3 = st.columns(3)
    max_pos_pct = p1.slider("Max per position (% of capital)", 5, 100, 20, 5)
    open_risk = p2.number_input("Already-open risk (% of capital)", 0.0, 20.0, 0.0, 0.25)
    max_port_risk = p3.number_input("Max total portfolio risk (%)", 0.5, 20.0, 6.0, 0.5)

    default_entry = 100.0; default_sl = 92.0
    sym_pick = "--"
    if use_stock:
        c4, c5 = st.columns(2)
        sym_pick = c4.selectbox("Stock", ["--"] + ALL_SYMS, key="ps_sym")
        if sym_pick != "--":
            row = scr[scr.Symbol == sym_pick].iloc[0]
            basis = c5.radio("Sizing basis", ["Current price", "Plan entry"], horizontal=True, key="ps_basis")
            default_entry = float(row.Price) if basis == "Current price" else float(row.Entry)
            default_sl = float(row.SL)
            c5.info(f"Auto-fill: Entry ₹{default_entry:.2f} (plan entry ₹{float(row.Entry):.2f}, "
                    f"price ₹{float(row.Price):.2f}), SL ₹{default_sl:.2f}")
            if not bool(row.get("Plan_Valid", True)):
                c5.warning(f"Is stock ka trade plan valid nahi: {row.get('Plan_Fail', '')}")
            elif not bool(row.get("Actionable", True)):
                c5.warning("Price abhi entry zone ke andar nahi hai - plan abhi actionable nahi.")

    c6, c7 = st.columns(2)
    entry_px = c6.number_input("Entry price (₹)", 0.01, 1_000_000.0, float(default_entry), 0.05)
    sl_px    = c7.number_input("Stop loss (₹)",  0.01, 1_000_000.0, float(default_sl),   0.05)

    risk_cap = capital * risk_pct / 100
    per_share_risk = entry_px - sl_px
    if per_share_risk <= 0:
        st.error("SL entry se neeche hona chahiye (long trade ke liye).")
    else:
        shares_by_risk = int(risk_cap / per_share_risk)
        shares_by_cap = int(capital / entry_px)          # can't buy more than capital allows
        shares_by_pos = int(capital * max_pos_pct / 100 / entry_px)   # per-position concentration cap
        room = max(0.0, max_port_risk - open_risk)       # portfolio heat left
        shares_by_port = int(capital * min(risk_pct, room) / 100 / per_share_risk)
        shares = max(0, min(shares_by_risk, shares_by_cap, shares_by_pos, shares_by_port))
        if open_risk + risk_pct > max_port_risk:
            st.warning(f"Portfolio risk limit: open {open_risk:.2f}% + naya {risk_pct:.2f}% > {max_port_risk:.1f}%. "
                       f"Size {room:.2f}% risk tak ghata di gayi.")
        if shares == shares_by_pos and shares_by_pos < min(shares_by_risk, shares_by_port):
            st.info(f"Per-position cap ({max_pos_pct}% of capital) lag gaya.")
        capital_deployed = shares * entry_px
        max_loss = shares * per_share_risk
        pct_capital = capital_deployed / capital * 100 if capital > 0 else 0
        if shares_by_risk > shares_by_cap:
            st.warning(f"SL bahut tight hai: risk ke hisaab se {shares_by_risk:,} shares aate, "
                       f"lekin capital sirf {shares_by_cap:,} ka allow karta hai — capital cap laga diya.")

        st.markdown("---")
        c8, c9, c10, c11 = st.columns(4)
        kpi(c8, "Shares", f"{shares:,}", "", "")
        kpi(c9, "Capital deployed", f"₹{capital_deployed:,.0f}", f"{pct_capital:.1f}% of capital",
            "y" if pct_capital > 50 else "")
        kpi(c10, "Max loss", f"₹{max_loss:,.0f}", f"{max_loss / capital * 100:.2f}% of capital", "r")
        kpi(c11, "Risk per share", f"₹{per_share_risk:.2f}",
            f"{(per_share_risk/entry_px*100):.1f}% of entry")

        st.markdown("#### Target outcomes")
        r = scr[scr.Symbol == sym_pick].iloc[0] if use_stock and sym_pick != "--" else None
        if r is not None:
            _rr1 = (float(r.T1) - entry_px) / per_share_risk if per_share_risk else 0
            if _rr1 < 1.0:
                st.error(f"R:R to T1 sirf {_rr1:.2f}x hai (<1) - risk reward se zyada hai. Trade skip karne layak.")
            elif _rr1 < 1.5:
                st.warning(f"R:R to T1 {_rr1:.2f}x - 1.5x se kam (costs ke baad aur kam).")
            targets = [("T1", float(r.T1)), ("T2", float(r.T2)), ("T3", float(r.T3))]
            tc = st.columns(3)
            for i, (name, tp) in enumerate(targets):
                profit = shares * (tp - entry_px)
                rr = (tp - entry_px) / per_share_risk if per_share_risk else 0
                kpi(tc[i], f"{name} ₹{tp:.2f}", f"+₹{profit:,.0f}", f"R:R {rr:.1f}x", "g")
        st.caption("⚠️ Ye ek calculator hai, recommendation nahi.")

if page == "🔔 Telegram":
    st.markdown("### 🔔 Telegram Alerts")
    st.caption("Do tarike: (1) GitHub Actions daily bhejega, (2) App me manual 'Send now'.")
    env_tok, env_chat = A.telegram_creds_from_env()
    tok = env_tok or st.session_state.get("tg_token", "")
    cid = env_chat or st.session_state.get("tg_chat", "")
    if not tok or not cid:
        st.warning("Pehle sidebar me Bot Token aur Chat ID save karo.")
    else:
        src = "GitHub Secrets" if env_tok and env_chat else "session"
        st.success(f"Token source: {src} | Chat: …{str(cid)[-3:]}")
        st.markdown("---")
        top_n = st.slider("Top N stocks in alert", 5, 25, 10)
        if st.button("📤 Send alert now"):
            msg = A.format_telegram_alert(scr, deals, breadth, f"{asof:%d %b %Y}",
                                          top_n=top_n, nifty=nifty_snap, stale_deals=DEALS_STALE)
            ok, tg_info = A.send_telegram_message(tok, cid, msg)
            if ok:
                st.success("✅ Alert bheja gaya! Phone check karo.")
                with st.expander("Message preview"):
                    st.code(msg)
            else:
                st.error(f"❌ Bhej nahi paya: {tg_info}")

        st.markdown("---")
        st.markdown("#### 🤖 Auto daily alert (GitHub Actions)")
        st.markdown("""
**Setup (ek baar):**
1. GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**
2. Add: `TELEGRAM_TOKEN` = bot token
3. Add: `TELEGRAM_CHAT_ID` = chat id
4. `.github/workflows/bhavcopy.yml` roz 7 PM IST pe auto chalega
        """)

if open_sym:
    detail_dialog(open_sym)
