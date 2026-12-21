"""Fault-isolated health registry for adapters and data sources.

Tracks OK / STALE / FAILED status per source so one broken feed never stops
the rest of the Smart Money Terminal from loading.
"""
from __future__ import annotations

import json
import os
import datetime
from typing import Any, Callable, Dict, Tuple

HEALTH_PATH = os.path.join("store", "curated", "health_status.json")


def _now_ist() -> str:
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M IST")


def load_health(path: str = HEALTH_PATH) -> Dict[str, Dict[str, Any]]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_health(registry: Dict[str, Dict[str, Any]], path: str = HEALTH_PATH) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def record_status(
    source_name: str,
    status: str,
    detail: str = "",
    asof: str = "",
    row_count: int = 0,
    path: str = HEALTH_PATH,
) -> Dict[str, Any]:
    reg = load_health(path)
    entry = {
        "source": source_name,
        "status": status.upper(),  # OK | STALE | FAILED
        "detail": detail,
        "asof": asof,
        "row_count": row_count,
        "updated_at": _now_ist(),
    }
    reg[source_name] = entry
    save_health(reg, path)
    return entry


def run_isolated(
    source_name: str,
    fn: Callable[[], Tuple[Any, str, int]],
    fallback: Any = None,
    path: str = HEALTH_PATH,
) -> Tuple[Any, Dict[str, Any]]:
    """Run an adapter function safely.

    `fn` must return `(data, asof_str, row_count)`.
    On failure, returns `(fallback, status_entry)` without raising.
    """
    try:
        data, asof, rows = fn()
        status = "OK" if rows > 0 else "STALE"
        entry = record_status(source_name, status, "Loaded cleanly", asof=asof, row_count=rows, path=path)
        return data, entry
    except Exception as exc:
        entry = record_status(source_name, "FAILED", f"{type(exc).__name__}: {exc}", asof="", row_count=0, path=path)
        return fallback, entry
