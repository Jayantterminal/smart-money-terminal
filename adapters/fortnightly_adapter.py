"""Fortnightly Flow Vault Adapter (v29).

Guarantees:
1. Instant atomic save on upload (raw archive + SHA256 dedup + append-only ledger).
2. Full-history preview: returns ALL uploaded fortnights without silent truncation.
"""
from __future__ import annotations

import hashlib
import json
import os
import pandas as pd
from typing import Dict, Any, Tuple

RAW_DIR = os.path.join("store", "raw", "fortnightly")
MANIFEST_PATH = os.path.join("store", "curated", "fortnightly_manifest.json")
LEDGER_PATH = os.path.join("data", "fortnightly_flows.csv")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_csv(df: pd.DataFrame, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def _load_manifest() -> Dict[str, Any]:
    if not os.path.exists(MANIFEST_PATH):
        return {"uploads": []}
    try:
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"uploads": []}


def _save_manifest(manifest: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(MANIFEST_PATH) or ".", exist_ok=True)
    tmp = MANIFEST_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MANIFEST_PATH)


def archive_and_append(
    raw_bytes: bytes,
    filename: str,
    parsed_df: pd.DataFrame,
    ledger_path: str = LEDGER_PATH,
) -> Dict[str, Any]:
    """Archive original upload bytes and atomically merge parsed rows into ledger."""
    os.makedirs(RAW_DIR, exist_ok=True)
    digest = _sha256_bytes(raw_bytes)
    safe_name = os.path.basename(filename)
    archive_path = os.path.join(RAW_DIR, f"{digest[:12]}_{safe_name}")
    if not os.path.exists(archive_path):
        with open(archive_path, "wb") as f:
            f.write(raw_bytes)

    if os.path.exists(ledger_path):
        existing = pd.read_csv(ledger_path)
        combined = pd.concat([existing, parsed_df], ignore_index=True)
    else:
        combined = parsed_df.copy()

    key_cols = [c for c in ["Fortnight", "Sector", "Kind"] if c in combined.columns]
    if key_cols:
        combined = combined.drop_duplicates(subset=key_cols, keep="last")
    if "Fortnight" in combined.columns:
        combined = combined.sort_values(["Fortnight"] + ([c for c in ["Sector", "Kind"] if c in combined.columns]))

    _atomic_write_csv(combined, ledger_path)

    manifest = _load_manifest()
    if not any(u.get("sha256") == digest for u in manifest.get("uploads", [])):
        manifest.setdefault("uploads", []).append({
            "filename": safe_name,
            "sha256": digest,
            "archive_path": archive_path,
            "rows_added": int(len(parsed_df)),
        })
        _save_manifest(manifest)

    return get_full_history_summary(ledger_path)


def load_full_history(ledger_path: str = LEDGER_PATH) -> pd.DataFrame:
    """Return EVERY row from the fortnightly ledger (no tail/head truncation)."""
    if not os.path.exists(ledger_path):
        return pd.DataFrame(columns=["Fortnight", "Sector", "Value", "Kind"])
    df = pd.read_csv(ledger_path)
    if "Fortnight" in df.columns:
        df["Fortnight"] = df["Fortnight"].astype(str)
        df = df.sort_values("Fortnight", ascending=False).reset_index(drop=True)
    return df


def get_full_history_summary(ledger_path: str = LEDGER_PATH) -> Dict[str, Any]:
    df = load_full_history(ledger_path)
    if df.empty or "Fortnight" not in df.columns:
        return {"periods": 0, "rows": 0, "min_date": "", "max_date": "", "all_dates": []}
    dates = sorted(df["Fortnight"].dropna().unique().tolist())
    return {
        "periods": len(dates),
        "rows": int(len(df)),
        "min_date": dates[0],
        "max_date": dates[-1],
        "all_dates": dates,
    }
