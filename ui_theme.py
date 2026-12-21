"""ui_theme.py - the one stylesheet of the app (light palette, readable text, own callout boxes).

Kept out of app.py so the page code stays readable. `apply_theme()` injects it once per run."""
import streamlit as st

CSS = r"""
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
[class*="st-key-card_"]{border:1px solid var(--line);border-radius:16px;padding:14px 16px;
 background:#ffffff;box-shadow:0 1px 4px rgba(249,115,22,.10);margin-bottom:8px;transition:all .15s}
[class*="st-key-card_"]:hover{border-color:var(--org);background:var(--org-l)}
[class*="st-key-card_"] button{width:100%;border-radius:12px;border:1px solid var(--org);background:var(--org-m);color:#000;font-weight:600}
[class*="st-key-card_"] button:hover{background:var(--org);color:#000;border-color:var(--org)}
.ct{font-size:1.02rem;font-weight:700;color:#000;margin-bottom:4px}
.cd{color:var(--mut);font-size:.86rem;line-height:1.35;margin-bottom:10px;min-height:3.4em}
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
[data-testid="stLinkButton"] a,[data-testid="stBaseButton-secondary"],[data-testid="stBaseButton-secondaryFormSubmit"]{
 background:var(--org-m)!important;color:#000!important;border:1px solid var(--org)!important;border-radius:10px!important;font-weight:600}
[data-testid="stLinkButton"] a:hover,[data-testid="stBaseButton-secondary"]:hover{background:var(--org)!important;color:#000!important}
[data-testid="stLinkButton"] a *{color:#000!important}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:12px;overflow:hidden}
[data-testid="stDialog"] div[role="dialog"],[data-testid="stModal"] div[role="dialog"],[role="dialog"],[role="dialog"]>div,
[data-testid="stDialog"]>div{background:#ffffff!important;color:#000!important}
[role="dialog"] h1,[role="dialog"] h2,[role="dialog"] h3,[role="dialog"] p,[role="dialog"] span,[role="dialog"] label{color:#000}
.ext a{color:#c2410c;font-weight:600}
/* callouts: fixed light background, black text, readable from a distance */
.co{border:1px solid;border-left-width:6px;border-radius:10px;padding:11px 16px;margin:8px 0;color:#000!important;
 font-size:1.02rem;font-weight:500;line-height:1.4;background:#fff7ed;border-color:#fdba74}
.co.note{background:#eff6ff;border-color:#60a5fa}.co.warn{background:#fffbeb;border-color:#f59e0b}
.co.ok{background:#f0fdf4;border-color:#22c55e}.co.bad{background:#fef2f2;border-color:#ef4444}
/* any Streamlit alert that is still used (fatal errors): force a light background so the text is never black on black */
[data-testid="stAlert"],[data-testid="stAlert"]>div,[data-testid="stAlertContainer"],
[data-baseweb="notification"]{background:#fff7ed!important;color:#000!important}
.stApp [data-testid="stMarkdownContainer"] li,.stApp [data-testid="stMarkdownContainer"] p{font-size:1.02rem}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] *{color:#1f2937!important;font-size:.95rem!important}
.pc{background:#fff;border:1px solid var(--line);border-radius:12px;padding:10px 16px;margin:4px 0}
.pc li{margin:2px 0;font-size:.9rem}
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
"""


def apply_theme():
    st.markdown(CSS, unsafe_allow_html=True)
