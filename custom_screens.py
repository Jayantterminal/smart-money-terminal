"""Logic of the "Create screen" page: the ratios on offer, applying conditions, and saving a screen in the page link."""
import json

import pandas as pd

# column: (label, group, print format for the table, format for the on-page table)
FIELDS = {
    "MCap_Cr": ("Market cap (₹ Cr)", "Size", "₹{:,.0f}", "₹%.0f"),
    "Sales_Cr": ("Sales, 12M (₹ Cr)", "Size", "₹{:,.0f}", "₹%.0f"),
    "Profit_Cr": ("Net profit, 12M (₹ Cr)", "Size", "₹{:,.0f}", "₹%.0f"),
    "PE": ("P/E", "Valuation", "{:.1f}", "%.1f"),
    "PB": ("P/B", "Valuation", "{:.2f}", "%.2f"),
    "PS": ("Price to sales", "Valuation", "{:.2f}", "%.2f"),
    "EV_EBITDA": ("EV / EBITDA", "Valuation", "{:.1f}", "%.1f"),
    "EPS": ("EPS (₹)", "Valuation", "₹{:,.1f}", "₹%.1f"),
    "ROE": ("ROE %", "Profitability", "{:.1f}%", "%.1f%%"),
    "ROA": ("Return on assets %", "Profitability", "{:.1f}%", "%.1f%%"),
    "ROIC": ("Return on capital %", "Profitability", "{:.1f}%", "%.1f%%"),
    "Net_Margin": ("Net margin %", "Profitability", "{:.1f}%", "%.1f%%"),
    "Op_Margin": ("Operating margin %", "Profitability", "{:.1f}%", "%.1f%%"),
    "Sales_Growth": ("Sales growth %", "Growth", "{:+.1f}%", "%+.1f%%"),
    "EPS_Growth": ("EPS growth %", "Growth", "{:+.1f}%", "%+.1f%%"),
    "Debt_Equity": ("Debt to equity", "Debt & cash", "{:.2f}", "%.2f"),
    "Debt_Assets": ("Debt / assets", "Debt & cash", "{:.2f}", "%.2f"),
    "Current_Ratio": ("Current ratio", "Debt & cash", "{:.2f}", "%.2f"),
    "Cash_Cr": ("Cash (₹ Cr)", "Debt & cash", "₹{:,.0f}", "₹%.0f"),
    "Debt_Cr": ("Total debt (₹ Cr)", "Debt & cash", "₹{:,.0f}", "₹%.0f"),
    "Div_Yield": ("Dividend yield %", "Dividend", "{:.2f}%", "%.2f%%"),
    "Payout_Pct": ("Dividend payout %", "Dividend", "{:.0f}%", "%.0f%%"),
    "Div_Cover": ("Dividend cover", "Dividend", "{:.1f}x", "%.1fx"),
    "Insider_Pct": ("Promoter / insider % (estimate)", "Holding", "{:.0f}%", "%.0f%%"),
    "Price": ("Close price (₹)", "Price", "₹{:,.2f}", "₹%.2f"),
    "Chg_Pct": ("1 day return %", "Price", "{:+.2f}%", "%+.2f%%"),
    "Ret_1W": ("1 week return %", "Price", "{:+.1f}%", "%+.1f%%"),
    "Ret_1M": ("1 month return %", "Price", "{:+.1f}%", "%+.1f%%"),
    "Ret_3M": ("3 month return %", "Price", "{:+.1f}%", "%+.1f%%"),
    "From_52W_High": ("From 52W high % (-5 = 5% below)", "Price", "{:+.1f}%", "%+.1f%%"),
    "Dist_200DMA": ("Above 200 DMA %", "Price", "{:+.1f}%", "%+.1f%%"),
    "RS_1M": ("vs Nifty, 1 month %", "Price", "{:+.1f}%", "%+.1f%%"),
    "Volume": ("Volume today (shares)", "Volume & delivery", "{:,.0f}", "%.0f"),
    "Avg_Turnover_Cr": ("Average turnover (₹ Cr a day)", "Volume & delivery", "₹{:,.1f}", "₹%.1f"),
    "Deliv_Per_1M": ("Delivery %, 1 month", "Volume & delivery", "{:.1f}%", "%.1f%%"),
    "Deliv_Qty_X": ("Delivery quantity vs normal (x)", "Volume & delivery", "{:.2f}x", "%.2fx"),
    "Score": ("Accumulation score", "Volume & delivery", "{:.0f}", "%.0f"),
}
OPS = ["Between", "More than", "Less than"]


def label(col):
    return f"{FIELDS[col][1]}: {FIELDS[col][0]}" if col in FIELDS else str(col)


def apply_spec(d, spec):
    """Rows of `d` that pass the saved screen. A stock with no figure for a ratio never passes that condition."""
    masks = []
    for c in spec.get("conds", []):
        col, op, a, b = c.get("col"), c.get("op"), c.get("a"), c.get("b")
        if col not in d.columns or (a is None and b is None):
            continue
        v = pd.to_numeric(d[col], errors="coerce")
        if op == "Between":
            lo, hi = (a, b) if a is None or b is None or a <= b else (b, a)
            m = v.notna()
            if lo is not None:
                m &= v >= lo
            if hi is not None:
                m &= v <= hi
        elif a is None:
            continue
        else:
            m = v > a if op == "More than" else v < a
        masks.append(m)
    keep = pd.Series(True, index=d.index)
    if masks:
        keep = masks[0]
        for m in masks[1:]:
            keep = (keep | m) if spec.get("any") else (keep & m)
    for col, key in (("Sector", "sectors"), ("Signal", "signals")):
        if spec.get(key) and col in d.columns:
            keep &= d[col].astype(str).isin(spec[key])
    return d[keep]


def query_lines(spec):
    out = []
    for c in spec.get("conds", []):
        name, op, a, b = FIELDS.get(c.get("col"), (c.get("col"),))[0], c.get("op"), c.get("a"), c.get("b")
        if op == "Between" and a is not None and b is not None:
            out.append(f"{name} between {min(a, b):,.10g} and {max(a, b):,.10g}")
        elif op == "Between" and (a is not None or b is not None):
            out.append(f"{name} {'at least' if a is not None else 'at most'} {(a if a is not None else b):,.10g}")
        elif a is not None:
            out.append(f"{name} {'>' if op == 'More than' else '<'} {a:,.10g}")
    joined = (" OR\n" if spec.get("any") else " AND\n").join(out)
    for key, word in (("sectors", "Sector"), ("signals", "Signal")):
        if spec.get(key):
            joined += ("\n" if joined else "") + f"{word}: " + ", ".join(spec[key])
    return joined


def encode(saved: dict) -> str:
    return json.dumps(saved, separators=(",", ":"), ensure_ascii=False)


def decode(text) -> dict:
    """{name: spec} from the page link. Anything malformed is ignored."""
    try:
        raw = json.loads(text)
        out = {}
        for name, spec in list(raw.items())[:20]:
            conds = [{"col": c["col"], "op": c["op"] if c.get("op") in OPS else "Between",
                      "a": None if c.get("a") is None else float(c["a"]),
                      "b": None if c.get("b") is None else float(c["b"])}
                     for c in spec.get("conds", []) if c.get("col") in FIELDS]
            out[str(name)[:40]] = {"conds": conds, "any": bool(spec.get("any")),
                                   "sectors": [str(x) for x in spec.get("sectors", [])],
                                   "signals": [str(x) for x in spec.get("signals", [])]}
        return out
    except Exception:
        return {}
