"""
fortnightly.py - sector rotation from an uploaded fortnightly sector-wise Excel (NSE / NSDL style).

The owner uploads one file every fortnight; each upload is merged into a small history file
(data/fortnightly_flows.csv) and the rotation table is rebuilt from the whole history:
  Latest   = net flow of the newest fortnight, per sector
  Previous = net flow of the fortnight before it
  Change   = Latest - Previous
  Quadrant = Leading (Latest >= 0, Change >= 0) | Improving (Latest < 0, Change >= 0)
             Weakening (Latest >= 0, Change < 0) | Lagging (Latest < 0, Change < 0)

Excel layouts differ from file to file, so nothing is hard-wired: the header row, sector column, value column and
fortnight date are guessed, shown to the user, and can be changed before saving. No Streamlit import here, so
everything is unit-tested.
"""
from __future__ import annotations

import difflib
import io
import os
import re

import numpy as np
import pandas as pd

HISTORY_NAME = "fortnightly_flows.csv"
HISTORY_COLS = ["Fortnight", "Sector", "Value", "Kind"]       # Kind: "flow" (net buy/sell) or "holding" (stock of money)
QUADRANTS = ["Leading", "Improving", "Weakening", "Lagging"]

_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE_PATTERNS = [
    r"\d{4}-\d{2}-\d{2}",                                              # 2026-12-15
    rf"\d{{1,2}}[\s\-/.]*{_MONTHS}[\s\-/.,]*\d{{2,4}}",               # 15-Dec-2026, 15 December 2026
    rf"{_MONTHS}\.?\s*\d{{1,2}}(?:st|nd|rd|th)?,?\s*\d{{4}}",         # Dec 15, 2026
    r"\d{1,2}[\-/.]\d{1,2}[\-/.]\d{2,4}",                              # 15/12/2026 (day first)
]
_TOTAL_RE = re.compile(r"^\s*(grand\s+)?(sub[\s\-]*)?total\b", re.I)
_SERIAL_RE = re.compile(r"^\s*(s\.?\s*no\.?|sr\.?\s*(no\.?)?|serial|#|index)\s*$", re.I)


# ----------------------------------------------------------------------------- reading the file
def _is_csv(name: str) -> bool:
    return str(name or "").lower().endswith(".csv")


def read_raw_sheets(file) -> dict:
    """{sheet name: DataFrame with no header} for an uploaded .xlsx/.xls/.csv (a path, bytes or an UploadedFile)."""
    name = getattr(file, "name", file if isinstance(file, str) else "")
    if isinstance(file, (bytes, bytearray)):
        file = io.BytesIO(file)
    if _is_csv(name):
        if hasattr(file, "seek"):
            file.seek(0)
        return {"CSV": pd.read_csv(file, header=None, dtype=object, keep_default_na=True, skip_blank_lines=False)}
    if hasattr(file, "seek"):
        file.seek(0)
    sheets = pd.read_excel(file, sheet_name=None, header=None, dtype=object)
    return {str(k): v for k, v in sheets.items() if v is not None and not v.dropna(how="all").empty}


def _num(x):
    """Cell -> float. Handles '1,234.5', '(1,234)' (negative), '-', '' and real numbers; NaN otherwise."""
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return np.nan
    if isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool):
        return float(x)
    s = str(x).strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace("Rs", "").strip()
    if s in ("", "-", "--", "NA", "N/A", "nan", "None"):
        return np.nan
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").rstrip("%").strip()
    try:
        v = float(s)
    except ValueError:
        return np.nan
    return -v if neg else v


def _is_labelish(x) -> bool:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return False
    if isinstance(x, (pd.Timestamp,)) or hasattr(x, "year"):
        return True
    return isinstance(x, str) and bool(x.strip()) and np.isnan(_num(x))


def find_header_row(raw: pd.DataFrame, scan: int = 30) -> int:
    """First row (within the top `scan`) that has 2+ text/date labels and is followed by a row containing numbers."""
    n = len(raw)
    for i in range(min(scan, n)):
        row = raw.iloc[i].tolist()
        if sum(_is_labelish(c) for c in row) < 2:
            continue
        for j in range(i + 1, min(i + 4, n)):
            nxt = raw.iloc[j].tolist()
            if any(not np.isnan(_num(c)) for c in nxt):
                return i
    return 0


def find_dates_in_text(text: str) -> list:
    out = []
    for pat in _DATE_PATTERNS:
        for m in re.finditer(pat, str(text or ""), flags=re.I):
            dt = pd.to_datetime(m.group(0), dayfirst=True, errors="coerce")
            if pd.notna(dt) and 2000 <= dt.year <= 2100:
                out.append(pd.Timestamp(dt).normalize())
    return out


def _header_label(x, j: int) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return f"col{j}"
    if hasattr(x, "year"):
        return pd.Timestamp(x).strftime("%Y-%m-%d")
    s = re.sub(r"\s+", " ", str(x)).strip()
    return s or f"col{j}"


def table_from_raw(raw: pd.DataFrame):
    """(clean table with real headers, text found above the header). Total rows and empty rows are dropped."""
    raw = raw.dropna(how="all").reset_index(drop=True)
    if raw.empty:
        return pd.DataFrame(), ""
    h = find_header_row(raw)
    above = " ".join(str(c) for r in raw.iloc[:h].itertuples(index=False) for c in r if pd.notna(c))
    labels, seen = [], {}
    for j, c in enumerate(raw.iloc[h].tolist()):
        lab = _header_label(c, j)
        seen[lab] = seen.get(lab, 0) + 1
        labels.append(lab if seen[lab] == 1 else f"{lab} ({seen[lab]})")
    tbl = raw.iloc[h + 1:].copy()
    tbl.columns = labels
    tbl = tbl.dropna(how="all").reset_index(drop=True)
    tbl = tbl.loc[:, [c for c in tbl.columns if not tbl[c].isna().all()]]
    first_text = None
    for c in tbl.columns:
        if tbl[c].map(_is_labelish).mean() > 0.5:
            first_text = c
            break
    if first_text is not None:
        tbl = tbl[~tbl[first_text].astype(str).str.match(_TOTAL_RE)].reset_index(drop=True)
    return tbl, above


# ----------------------------------------------------------------------------- guessing the columns
def is_history_csv(tbl: pd.DataFrame) -> bool:
    return not tbl.empty and set(HISTORY_COLS).issubset(set(map(str, tbl.columns)))


def numeric_columns(tbl: pd.DataFrame) -> list:
    out = []
    for c in tbl.columns:
        if _SERIAL_RE.match(str(c)):
            continue
        vals = tbl[c].map(_num)
        if len(vals) and vals.notna().mean() >= 0.6:
            out.append(c)
    return out


def text_columns(tbl: pd.DataFrame) -> list:
    return [c for c in tbl.columns if tbl[c].map(_is_labelish).mean() > 0.5]


def _date_of_header(label: str):
    s = str(label).strip()
    for pat in _DATE_PATTERNS:
        if re.fullmatch(pat, s, flags=re.I):
            d = pd.to_datetime(s, dayfirst=True, errors="coerce")
            if pd.notna(d):
                return pd.Timestamp(d).normalize()
    return None


def guess_columns(tbl: pd.DataFrame) -> dict:
    """{'sector': col|None, 'value': col|None, 'wide': {col: Timestamp}, 'kind': 'flow'|'holding'}"""
    wide = {c: _date_of_header(c) for c in tbl.columns}
    wide = {c: d for c, d in wide.items() if d is not None and c in numeric_columns(tbl)}
    texts = text_columns(tbl)
    sector = texts[0] if texts else None
    nums = [c for c in numeric_columns(tbl) if c not in wide]
    value = None
    for kw in ("net investment", "net flow", "net purchase", "net buy", "net", "investment", "flow"):
        hit = [c for c in nums if kw in str(c).lower() and "gross" not in str(c).lower()]
        if hit:
            value = hit[0]
            break
    if value is None and nums:
        value = nums[0]
    low = str(value or "").lower()
    kind = "holding" if re.search(r"\bauc\b|holding|aum|assets under|market value|outstanding", low) else "flow"
    return {"sector": sector, "value": value, "wide": wide, "kind": kind}


def guess_fortnight(above_text: str, sheet: str = "", filename: str = ""):
    """Latest date mentioned above the table, in the sheet name or in the file name (None if there is none)."""
    found = find_dates_in_text(" ".join([str(above_text or ""), str(sheet or ""), str(filename or "")]))
    return max(found) if found else None


# ----------------------------------------------------------------------------- long format + history
def clean_sector_name(x) -> str:
    return re.sub(r"\s+", " ", str(x)).strip()


def build_long(tbl: pd.DataFrame, sector_col, value_col=None, fortnight=None, wide: dict | None = None,
               kind: str = "flow") -> pd.DataFrame:
    """Rows of (Fortnight, Sector, Value, Kind). Either one value column + one fortnight date, or `wide` =
    {column: date} when every fortnight is its own column."""
    if tbl is None or tbl.empty or sector_col not in tbl.columns:
        return pd.DataFrame(columns=HISTORY_COLS)
    sec = tbl[sector_col].map(clean_sector_name)
    keep = sec.ne("") & ~sec.str.lower().isin(["nan", "none"]) & ~sec.str.match(_TOTAL_RE)
    parts = []
    pairs = list(wide.items()) if wide else ([(value_col, fortnight)] if value_col is not None else [])
    for col, dt in pairs:
        if col not in tbl.columns or dt is None:
            continue
        v = tbl[col].map(_num)
        part = pd.DataFrame({"Fortnight": pd.Timestamp(dt).strftime("%Y-%m-%d"), "Sector": sec, "Value": v, "Kind": kind})
        parts.append(part[keep & v.notna()])
    if not parts:
        return pd.DataFrame(columns=HISTORY_COLS)
    out = pd.concat(parts, ignore_index=True)
    return out.groupby(["Fortnight", "Sector", "Kind"], as_index=False, sort=True)["Value"].sum()[HISTORY_COLS]


def history_path(data_dir: str) -> str:
    return os.path.join(data_dir, HISTORY_NAME)


def load_history(data_dir: str) -> pd.DataFrame:
    try:
        h = pd.read_csv(history_path(data_dir), keep_default_na=False, na_values=[""])
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame(columns=HISTORY_COLS)
    if not set(HISTORY_COLS).issubset(h.columns):
        return pd.DataFrame(columns=HISTORY_COLS)
    h = h[HISTORY_COLS].copy()
    h["Fortnight"] = pd.to_datetime(h["Fortnight"], errors="coerce").dt.strftime("%Y-%m-%d")
    h["Value"] = pd.to_numeric(h["Value"], errors="coerce")
    return h.dropna(subset=["Fortnight", "Value"]).reset_index(drop=True)


def merge_history(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """A re-upload of the same fortnight replaces that fortnight's rows (same sector) instead of adding to them."""
    frames = [f for f in (old, new) if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame(columns=HISTORY_COLS)
    both = pd.concat(frames, ignore_index=True)[HISTORY_COLS]
    both = both.drop_duplicates(["Fortnight", "Sector"], keep="last")
    return both.sort_values(["Fortnight", "Sector"]).reset_index(drop=True)


def save_history(data_dir: str, hist: pd.DataFrame) -> None:
    os.makedirs(data_dir, exist_ok=True)
    tmp = history_path(data_dir) + ".tmp"
    hist[HISTORY_COLS].to_csv(tmp, index=False)
    os.replace(tmp, history_path(data_dir))


def drop_fortnights(hist: pd.DataFrame, dates) -> pd.DataFrame:
    return hist[~hist["Fortnight"].isin(list(dates))].reset_index(drop=True)


def fortnights(hist: pd.DataFrame) -> list:
    return sorted(hist["Fortnight"].unique().tolist()) if hist is not None and not hist.empty else []


# ----------------------------------------------------------------------------- rotation
def flows_table(hist: pd.DataFrame) -> pd.DataFrame:
    """Sector x fortnight matrix of net flows. 'holding' rows become the change from the previous fortnight."""
    if hist is None or hist.empty:
        return pd.DataFrame()
    parts = []
    for kind, h in hist.groupby("Kind"):
        m = h.pivot_table(index="Sector", columns="Fortnight", values="Value", aggfunc="sum").sort_index(axis=1)
        if kind == "holding":
            m = m.diff(axis=1).iloc[:, 1:]                  # first fortnight has nothing to compare with
        parts.append(m)
    m = pd.concat(parts, axis=0) if len(parts) > 1 else parts[0]
    return m.groupby(level=0).sum(min_count=1).sort_index(axis=1)


def rotation(hist: pd.DataFrame, window: int = 4) -> pd.DataFrame:
    """One row per sector: Latest, Previous, Change, Quadrant, Last-N-fortnight total. Empty if no data."""
    m = flows_table(hist)
    if m.empty or m.shape[1] == 0:
        return pd.DataFrame()
    cols = list(m.columns)
    latest_col = cols[-1]
    prev_col = cols[-2] if len(cols) >= 2 else None
    out = pd.DataFrame({"Sector": m.index})
    out["Latest"] = m[latest_col].values
    out["Previous"] = m[prev_col].values if prev_col else np.nan
    out["Change"] = out["Latest"] - out["Previous"]
    out[f"Last_{window}"] = m[cols[-window:]].sum(axis=1, min_count=1).values
    out["Fortnights"] = m.notna().sum(axis=1).values

    def _q(r):
        if pd.isna(r.Latest):
            return "Lagging"
        if pd.isna(r.Change):                               # only one fortnight uploaded so far: sign of the flow only
            return "Leading" if r.Latest >= 0 else "Lagging"
        if r.Latest >= 0 and r.Change >= 0: return "Leading"
        if r.Latest < 0 and r.Change >= 0: return "Improving"
        if r.Latest >= 0 and r.Change < 0: return "Weakening"
        return "Lagging"
    out["Quadrant"] = out.apply(_q, axis=1)
    out["Latest_Date"] = latest_col
    return out.sort_values(["Change", "Latest"], ascending=False, na_position="last").reset_index(drop=True)


# ----------------------------------------------------------------------------- matching sector names
_ALIASES = {
    "fmcg": "fast moving consumer goods", "it": "information technology", "auto": "automobile and auto components",
    "automobile": "automobile and auto components", "banks": "financial services", "banking": "financial services",
    "bank": "financial services", "financials": "financial services", "finance": "financial services",
    "pharma": "healthcare", "pharmaceuticals": "healthcare", "health care": "healthcare",
    "oil gas": "oil gas and consumable fuels", "oil and gas": "oil gas and consumable fuels",
    "metals": "metals and mining", "metal": "metals and mining", "realty": "realty", "real estate": "realty",
    "telecom": "telecommunication", "capital goods": "capital goods", "infrastructure": "construction",
    "consumer goods": "fast moving consumer goods", "media": "media entertainment and publication",
    "cement": "construction materials", "textile": "textiles", "services": "services",
}


def norm_sector(name) -> str:
    s = str(name).lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return _ALIASES.get(s, s)


def match_sectors(upload_names, app_sectors) -> dict:
    """{uploaded sector name: matching sector name used by the app, or None}. Exact after normalising, then a
    containment check, then a close-spelling match."""
    app = [str(a) for a in app_sectors if str(a) and str(a) not in ("Unknown", "Other", "nan")]
    by_norm = {norm_sector(a): a for a in app}
    out = {}
    for u in upload_names:
        n = norm_sector(u)
        hit = by_norm.get(n)
        if hit is None:
            cont = [a for k, a in by_norm.items() if k and (k in n or n in k) and min(len(k), len(n)) >= 5]
            hit = cont[0] if len(cont) == 1 else None
        if hit is None:
            close = difflib.get_close_matches(n, list(by_norm), n=1, cutoff=0.72)
            hit = by_norm[close[0]] if close else None
        out[u] = hit
    return out


def good_app_sectors(rot: pd.DataFrame, app_sectors) -> tuple:
    """(set of app sector names that are Leading/Improving in the upload, list of uploaded names with no match)."""
    if rot is None or rot.empty:
        return set(), []
    mp = match_sectors(rot.Sector.tolist(), app_sectors)
    good = {mp[s] for s in rot[rot.Quadrant.isin(["Leading", "Improving"])].Sector if mp.get(s)}
    return good, [s for s, v in mp.items() if v is None]
