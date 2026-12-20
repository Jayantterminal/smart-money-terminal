"""
snapshot.py - the daily job's finished result, saved to files that the app only has to READ.

Why: the app used to download ~65 days of NSE bhavcopy and recompute everything on every cold start
(~15 s, and NSE can block cloud IPs). Now daily_job.py computes once and writes data/snapshot/*; the app loads
those files in well under a second. If no usable snapshot exists the app falls back to the old live path.

Files (all in data/snapshot/):
  screener.csv.gz   one row per stock, every engine column
  history.csv.gz    last ~65 sessions of bhavcopy for the screened symbols + symbols in the signal log
  bh10.csv.gz       10-day momentum table
  deals.csv.gz / insider.csv.gz / nifty.csv.gz
  meta.json         as-of date, run time, stats, breadth, Nifty snapshot, FII/DII, row counts (written LAST)

meta.json is written last and carries row counts, so a half-written or mismatched snapshot is rejected
instead of silently shown.
"""
from __future__ import annotations

import json
import os
import hashlib
from datetime import datetime

import numpy as np
import pandas as pd

SCHEMA = 1
FILES = {"scr": "screener.csv.gz", "hist": "history.csv.gz", "bh10": "bh10.csv.gz",
         "deals": "deals.csv.gz", "insider": "insider.csv.gz", "nifty": "nifty.csv.gz"}
BOOL_COLS = ["Wide_Range", "Plan_Valid", "Actionable", "Is_New_Listing", "Has_Split_Adjust", "New_Signal",
             "Above_200DMA_Flag"]
_FLOAT_FMT = "%.10g"


def snapshot_dir(data_dir: str) -> str:
    return os.path.join(data_dir, "snapshot")


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return str(o)
    return str(o)


def _write_csv(df: pd.DataFrame, path: str) -> None:
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False, compression="gzip", float_format=_FLOAT_FMT)
    os.replace(tmp, path)


def save_snapshot(data_dir: str, scr, hist, bh10, deals, insider, nifty, meta: dict) -> dict:
    """Write every file, then meta.json last. Returns the meta that was written."""
    d = snapshot_dir(data_dir)
    os.makedirs(d, exist_ok=True)
    frames = {"scr": scr, "hist": hist, "bh10": bh10, "deals": deals, "insider": insider, "nifty": nifty}
    rows = {}
    checksums = {}
    for key, df in frames.items():
        df = pd.DataFrame() if df is None else df
        _write_csv(df, os.path.join(d, FILES[key]))
        rows[key] = int(len(df))
        with open(os.path.join(d, FILES[key]), "rb") as f:
            checksums[key] = hashlib.sha256(f.read()).hexdigest()
    m = dict(meta)
    m.update({"schema": SCHEMA, "rows": rows, "sha256": checksums,
              "written_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    tmp = os.path.join(d, "meta.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1, default=_json_default)
    os.replace(tmp, os.path.join(d, "meta.json"))
    return m


def meta_mtime(data_dir: str) -> float:
    """Cheap cache key for the app: changes whenever a new snapshot is written."""
    try:
        return os.path.getmtime(os.path.join(snapshot_dir(data_dir), "meta.json"))
    except OSError:
        return 0.0


def _read(path: str) -> pd.DataFrame:
    try:
        # keep_default_na=False: the text "None" (Fresh column) and symbols like "NA" must stay text
        return pd.read_csv(path, keep_default_na=False, na_values=[""])
    except (pd.errors.EmptyDataError, FileNotFoundError):
        return pd.DataFrame()


def load_snapshot(data_dir: str):
    """Returns a dict (scr, hist, bh10, deals, insider, nifty, meta) or None if missing / incomplete / wrong schema."""
    d = snapshot_dir(data_dir)
    mp = os.path.join(d, "meta.json")
    if not os.path.exists(mp):
        return None
    try:
        with open(mp, encoding="utf-8") as f:
            meta = json.load(f)
        if meta.get("schema") != SCHEMA:
            return None
        out = {"meta": meta}
        for key, fn in FILES.items():
            file_path = os.path.join(d, fn)
            with open(file_path, "rb") as f:
                actual_hash = hashlib.sha256(f.read()).hexdigest()
            expected_hash = meta.get("sha256", {}).get(key)
            if not expected_hash or actual_hash != expected_hash:
                return None                      # missing checksum / modified or mixed snapshot
            df = _read(file_path)
            if len(df) != int(meta.get("rows", {}).get(key, -1)):
                return None
            out[key] = df
        scr = out["scr"]
        if scr.empty or "Symbol" not in scr.columns:
            return None
        for c in BOOL_COLS:
            if c in scr.columns:
                scr[c] = scr[c].fillna(False).astype(bool)
        for c in ("Reentry", "Last5", "Tier_Note", "Plan_Fail", "Valid_Until", "Gate_Fail", "Company"):
            if c in scr.columns:
                scr[c] = scr[c].fillna("").astype(str)
        if "Fresh" in scr.columns:
            scr["Fresh"] = scr["Fresh"].fillna("None").astype(str)
        if not out["hist"].empty:
            out["hist"]["Date"] = pd.to_datetime(out["hist"]["Date"], errors="coerce")
        if not out["nifty"].empty:
            out["nifty"]["Date"] = pd.to_datetime(out["nifty"]["Date"], errors="coerce")
        scr.attrs["stats"] = dict(meta.get("stats", {}))
        return out
    except Exception:
        return None


def snapshot_age_days(meta: dict, today=None) -> int | None:
    """Calendar days between the snapshot's as-of date and today (None if unknown)."""
    try:
        a = pd.Timestamp(meta["asof"]).normalize()
        t = pd.Timestamp(today or datetime.now()).normalize()
        return int((t - a).days)
    except Exception:
        return None
