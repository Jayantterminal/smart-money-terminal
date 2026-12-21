"""Delivery % & Spike Filter Adapter (NSE MTO helper, v29).

Scores swing/long-term accumulation candidates using delivery percentage
without requiring stock F&O feeds.
"""
from __future__ import annotations

import pandas as pd


def compute_delivery_conviction(df: pd.DataFrame) -> pd.DataFrame:
    """Attach a simple `delivery_conviction` flag when delivery columns exist.

    Safe no-op if the upstream snapshot doesn't include delivery columns.
    """
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    deliv_col = next((c for c in ["delivery_pct", "DELIV_PER", "deliv_pct"] if c in out.columns), None)
    if deliv_col is None:
        out["delivery_conviction"] = "N/A"
        return out
    vals = pd.to_numeric(out[deliv_col], errors="coerce").fillna(0.0)
    out["delivery_conviction"] = vals.apply(
        lambda v: "HIGH" if v >= 55 else ("MEDIUM" if v >= 35 else "LOW")
    )
    return out
