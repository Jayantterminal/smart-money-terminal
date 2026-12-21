"""
ui_utils.py - pure helpers for app.py (no Streamlit import, so they can be unit-tested).
"""
from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import time
from urllib.parse import quote

import numpy as np
import pandas as pd

GREEN, RED, INK, PAPER = "#15803d", "#dc2626", "#000000", "#ffffff"

SIGNAL_STYLE = {
    "Strong Accumulation": "background-color:#dcfce7;color:#14532d;font-weight:700",
    "Accumulation": "background-color:#f0fdf4;color:#15803d;font-weight:600",
    "Distribution": "background-color:#fef2f2;color:#b91c1c;font-weight:600",
}
ZONE_STYLE = {
    "In zone": f"color:{GREEN};font-weight:600",
    "Above zone": "color:#c2410c;font-weight:600",
    "Below zone": f"color:{RED};font-weight:600",
}


# ----------------------------------------------------------------------------- links / sizes
def tradingview_url(symbol: str) -> str:
    return f"https://www.tradingview.com/chart/?symbol={quote('NSE:' + str(symbol), safe=':')}"


def screener_url(symbol: str) -> str:
    return f"https://www.screener.in/company/{quote(str(symbol), safe='')}/"


def table_height(n_rows: int, row_px: int = 35, header_px: int = 40, min_rows: int = 1, max_px: int = 640) -> int:
    """Height that fits the rows (so 7 stocks do not leave a big empty block) but never taller than max_px."""
    rows = max(int(n_rows), min_rows)
    return int(min(header_px + row_px * rows + 4, max_px))


def age_label(age) -> str:
    try:
        a = int(age)
    except (TypeError, ValueError):
        return "-"
    if a <= 0:
        return "-"
    return "New" if a == 1 else f"{a}d"


def clicked_row(ev):
    """Row position of the tapped cell (or row) in a st.dataframe selection state; None when nothing is selected.
    Works with the dict stored in session_state and with the event object the call returns."""
    sel = None
    try:
        sel = ev["selection"]
    except Exception:
        sel = getattr(ev, "selection", None)
    if sel is None:
        return None

    def get(name):
        try:
            return sel[name]
        except Exception:
            return getattr(sel, name, None)

    try:
        cells = get("cells") or []
        if len(cells):
            return int(cells[0][0])
        rows = get("rows") or []
        if len(rows):
            return int(rows[0])
    except Exception:
        pass
    return None


# ----------------------------------------------------------------------------- table view
ESTAT = {"In zone": "In zone", "Above zone (wait)": "Above zone", "Below zone": "Below zone"}


def prepare_view(d: pd.DataFrame) -> pd.DataFrame:
    """Display-only copy: friendly zone labels, 'Age' (New / 2d ...), Fresh '-' when none, Company fallback."""
    v = d.copy()
    if "Entry_Status" in v.columns:
        v["Entry_Status"] = v["Entry_Status"].map(ESTAT).fillna(v["Entry_Status"])
    if "Signal_Age" in v.columns:
        v["Age"] = v["Signal_Age"].map(age_label)
    if "Fresh" in v.columns:
        v["Fresh"] = v["Fresh"].replace({"None": "-", "": "-"}).fillna("-")
    if "Reentry" in v.columns:
        v["Reentry"] = v["Reentry"].map(lambda x: "-" if (pd.isna(x) or "First time" in str(x) or str(x) == "") else str(x))
    if "Company" not in v.columns and "Symbol" in v.columns:
        v["Company"] = v["Symbol"]
    # a plan that is not valid has no meaningful risk / reward
    if "Plan_Valid" in v.columns:
        bad = ~v["Plan_Valid"].fillna(False).astype(bool)
        for c in ("Risk_Pct", "RR_Net", "SL", "T1"):
            if c in v.columns:
                v[c] = v[c].where(~bad, np.nan)
    return v


def _sign_style(x) -> str:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(f) or f == 0:
        return ""
    return f"color:{GREEN};font-weight:600" if f > 0 else f"color:{RED};font-weight:600"


def style_table(view: pd.DataFrame, fmts: dict | None = None, sign_cols=(), signal_col="Signal", zone_col="Entry_Status"):
    """pandas Styler for st.dataframe. Two jobs:
      * every cell gets an explicit white background / black text, so the table stays readable even when the
        browser forces Streamlit's dark theme (the grid is drawn on a canvas and ignores our CSS);
      * green / red for change columns, coloured Signal and 'price vs zone'.
    `fmts` maps column -> python format string ("₹{:,.2f}") and is shown by Streamlit while the underlying
    numbers stay numeric (so sorting works)."""
    def paint(df):
        out = pd.DataFrame(f"background-color:{PAPER};color:{INK}", index=df.index, columns=df.columns)
        for c in sign_cols:
            if c in df.columns:
                out[c] = [f"background-color:{PAPER};" + (_sign_style(x) or f"color:{INK}") for x in df[c]]
        if signal_col in df.columns:
            out[signal_col] = [SIGNAL_STYLE.get(x, f"background-color:{PAPER};color:{INK}") for x in df[signal_col]]
        if zone_col in df.columns:
            out[zone_col] = [f"background-color:{PAPER};" + ZONE_STYLE.get(x, f"color:{INK}") for x in df[zone_col]]
        return out

    sty = view.style.apply(paint, axis=None)
    fm = {c: f for c, f in (fmts or {}).items() if c in view.columns}
    if fm:
        sty = sty.format(fm, na_rep="-")
    return sty


# ----------------------------------------------------------------------------- position size
def position_size(capital: float, risk_pct: float, entry: float, sl: float, max_position_pct: float = 20.0) -> dict:
    """Shares to buy so that a stop-out loses `risk_pct` of capital, capped at `max_position_pct` of capital."""
    res = {"ok": False, "error": "", "qty": 0, "value": 0.0, "risk_amt": 0.0, "risk_pct_actual": 0.0,
           "position_pct": 0.0, "capped": False}
    try:
        capital, risk_pct, entry, sl = float(capital), float(risk_pct), float(entry), float(sl)
    except (TypeError, ValueError):
        res["error"] = "Enter numbers only."
        return res
    if capital <= 0 or risk_pct <= 0 or entry <= 0:
        res["error"] = "Capital, risk % and entry must be above zero."
        return res
    per_share = entry - sl
    if per_share <= 0:
        res["error"] = "Stop loss must be below the entry price."
        return res
    by_risk = math.floor(capital * risk_pct / 100 / per_share)
    by_cap = math.floor(capital * max_position_pct / 100 / entry)
    qty = max(0, min(by_risk, by_cap))
    res.update({"ok": True, "qty": int(qty), "value": qty * entry, "risk_amt": qty * per_share,
                "risk_pct_actual": qty * per_share / capital * 100, "position_pct": qty * entry / capital * 100,
                "capped": by_cap < by_risk})
    if qty == 0:
        res["error"] = "Capital is too small for even one share at this risk."
    return res


# ----------------------------------------------------------------------------- password
_PBKDF2 = "pbkdf2_sha256"


def make_password_hash(password: str, iterations: int = 200_000, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"{_PBKDF2}${iterations}${salt.hex()}${dk.hex()}"


def verify_password(entered: str, plain: str = "", hashed: str = "") -> bool:
    """Prefers a stored hash (APP_PASSWORD_HASH) over a plain APP_PASSWORD. Constant-time comparison."""
    entered = entered or ""
    if hashed:
        try:
            scheme, it, salt_hex, h_hex = hashed.split("$")
            if scheme != _PBKDF2:
                return False
            dk = hashlib.pbkdf2_hmac("sha256", entered.encode(), bytes.fromhex(salt_hex), int(it))
            return hmac.compare_digest(dk.hex(), h_hex)
        except Exception:
            return False
    if plain:
        return hmac.compare_digest(entered.encode(), plain.encode())
    return False


class LoginGuard:
    """Soft lockout: after `max_fails` wrong passwords in a row the gate is closed for `base_lock` seconds,
    doubling on every further failure (cap `max_lock`). One success resets it. The state is process-wide
    (the app keeps one instance), so opening a fresh browser tab does not reset the counter."""

    def __init__(self, max_fails: int = 5, base_lock: int = 30, max_lock: int = 900):
        self.max_fails, self.base_lock, self.max_lock = max_fails, base_lock, max_lock
        self.fails = 0
        self.locked_until = 0.0

    def seconds_locked(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        return max(0, int(math.ceil(self.locked_until - now)))

    def fail(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        self.fails += 1
        if self.fails >= self.max_fails:
            lock = min(self.max_lock, self.base_lock * 2 ** (self.fails - self.max_fails))
            self.locked_until = now + lock
            return int(lock)
        return 0

    def ok(self) -> None:
        self.fails = 0
        self.locked_until = 0.0
