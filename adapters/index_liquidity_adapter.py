"""Nifty / Sensex Liquidity & Regime Adapter (v29).

Lightweight, fault-isolated regime summary for index traders who do NOT trade
stock F&O and want cash-flow/liquidity context around Nifty & Sensex.
"""
from __future__ import annotations

import json
import os
from typing import Dict, Any

LAST_RUN_PATH = os.path.join("data", "last_run.json")


def get_index_regime_snapshot(last_run_path: str = LAST_RUN_PATH) -> Dict[str, Any]:
    """Build a lightweight regime & breadth card from existing daily snapshot."""
    if not os.path.exists(last_run_path):
        return {
            "status": "NO_DATA",
            "asof": "",
            "universe": 0,
            "accumulation": 0,
            "acc_ratio_pct": 0.0,
            "delivery_cov_pct": 0.0,
            "regime_tag": "NEUTRAL",
        }
    with open(last_run_path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    stocks = int(meta.get("stocks", 0) or 0)
    acc = int(meta.get("accumulation", 0) or 0)
    info = meta.get("info", {}) or {}
    cov = float(info.get("delivery_cov", 0.0) or 0.0)
    ratio = round((acc / stocks) * 100.0, 2) if stocks > 0 else 0.0

    if ratio >= 28.0:
        tag = "RISK-ON / BROAD ACCUMULATION"
    elif ratio >= 15.0:
        tag = "SELECTIVE / NEUTRAL"
    else:
        tag = "DEFENSIVE / LOW BREADTH"

    return {
        "status": "OK",
        "asof": str(meta.get("asof", "")),
        "universe": stocks,
        "accumulation": acc,
        "fresh": int(meta.get("fresh", 0) or 0),
        "acc_ratio_pct": ratio,
        "delivery_cov_pct": cov,
        "regime_tag": tag,
    }
