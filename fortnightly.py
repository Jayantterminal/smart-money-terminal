"""
fortnightly.py - sector rotation from an uploaded fortnightly sector-wise Excel (NSE / NSDL style).

The owner uploads one file every fortnight; each upload is merged into a small history file
(data/fortnightly_flows.csv) and the rotation table is rebuilt from the whole history:
  Latest   = net flow of the newest fortnight, per sector
  Previous = net flow of the fortnight before it
  Change   = Latest - Previous
  Quadrant = Leading (Latest >= 0, Change >= 0) | Improving (Latest < 0, Change >= 0)
             Weakening (Latest >= 0, Change < 0) | Lagging (Latest < 0, Change < 0)

Two kinds of file are understood:
  * the NSDL "FPI fortnightly sector-wise" report (24 sectors x 4 blocks: AUC at the start, net investment of the two
    fortnights, AUC at the end; INR Cr and USD Mn side by side) - recognised automatically, see parse_nsdl();
  * any other simple table (one sector column + one value column, or one column per fortnight): the header row, sector
    column, value column and fortnight date are guessed, shown to the user and can be changed before saving.
No Streamlit import here, so everything is unit-tested.
"""
from __future__ import annotations

import difflib
import io
import os
import re

import numpy as np
import pandas as pd

HISTORY_NAME = "fortnightly_flows.csv"
EXTRA_COLS = ["Source", "SavedAt"]     # where the number came from (file | block | currency | category | Excel cell), and when it was saved
HISTORY_COLS = ["Fortnight", "Sector", "Value", "Kind"]       # Kind: "flow" (net buy/sell), "holding" (flow = change) or "auc"
NON_SECTORS = {"sovereign", "others", "other", "grand total", "total"}   # in the NSDL file but not stock sectors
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


ALL_COLS = HISTORY_COLS + EXTRA_COLS


def _extras(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in EXTRA_COLS:
        if c not in out.columns:
            out[c] = ""
        out[c] = out[c].fillna("").astype(str)
    return out[ALL_COLS]


def history_path(data_dir: str) -> str:
    return os.path.join(data_dir, HISTORY_NAME)


def load_history(data_dir: str) -> pd.DataFrame:
    try:
        h = pd.read_csv(history_path(data_dir), keep_default_na=False, na_values=[""])
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame(columns=ALL_COLS)
    if not set(HISTORY_COLS).issubset(h.columns):
        return pd.DataFrame(columns=ALL_COLS)
    h = _extras(h)
    h["Fortnight"] = pd.to_datetime(h["Fortnight"], errors="coerce").dt.strftime("%Y-%m-%d")
    h["Value"] = pd.to_numeric(h["Value"], errors="coerce")
    return h.dropna(subset=["Fortnight", "Value"]).reset_index(drop=True)


def merge_history(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """A re-upload of the same fortnight replaces that fortnight's rows (same sector) instead of adding to them."""
    frames = [_extras(f) for f in (old, new) if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame(columns=ALL_COLS)
    both = pd.concat(frames, ignore_index=True)
    both = both.drop_duplicates(["Fortnight", "Sector", "Kind"], keep="last")
    return both.sort_values(["Fortnight", "Sector", "Kind"]).reset_index(drop=True)


def save_history(data_dir: str, hist: pd.DataFrame) -> None:
    os.makedirs(data_dir, exist_ok=True)
    tmp = history_path(data_dir) + ".tmp"
    _extras(hist).to_csv(tmp, index=False)
    os.replace(tmp, history_path(data_dir))


def drop_fortnights(hist: pd.DataFrame, dates) -> pd.DataFrame:
    return hist[~hist["Fortnight"].isin(list(dates))].reset_index(drop=True)


UNDO_DAYS = 7


def _recent_mask(hist: pd.DataFrame, today, days: int = UNDO_DAYS) -> pd.Series:
    sv = pd.to_datetime(hist["SavedAt"], errors="coerce") if "SavedAt" in hist.columns else pd.Series(pd.NaT, index=hist.index)
    return sv.notna() & (sv >= pd.Timestamp(today).normalize() - pd.Timedelta(days=days))


def undoable_fortnights(hist: pd.DataFrame, today, days: int = UNDO_DAYS) -> list:
    """Fortnights whose rows were saved in the last `days` days. Anything older (or from before this rule) is permanent."""
    if hist is None or hist.empty:
        return []
    return sorted(hist.loc[_recent_mask(hist, today, days), "Fortnight"].unique().tolist())


def undo_recent(hist: pd.DataFrame, dates, today, days: int = UNDO_DAYS) -> pd.DataFrame:
    """Removes only rows of the given fortnights that were saved within the undo window; older rows stay."""
    kill = hist["Fortnight"].isin(list(dates)) & _recent_mask(hist, today, days)
    return hist[~kill].reset_index(drop=True)


def fortnights(hist: pd.DataFrame) -> list:
    """Fortnight end dates that carry flow data (AUC-only dates are not fortnights)."""
    if hist is None or hist.empty:
        return []
    return sorted(hist.loc[hist["Kind"] != "auc", "Fortnight"].unique().tolist())


# ----------------------------------------------------------------------------- rotation
def flows_table(hist: pd.DataFrame) -> pd.DataFrame:
    """Sector x fortnight matrix of net flows. 'holding' rows become the change from the previous fortnight; 'auc'
    rows (levels, used only to scale flows) are ignored here."""
    if hist is None or hist.empty:
        return pd.DataFrame()
    parts = []
    for kind, h in hist.groupby("Kind"):
        if kind == "auc":
            continue
        m = h.pivot_table(index="Sector", columns="Fortnight", values="Value", aggfunc="sum").sort_index(axis=1)
        if kind == "holding":
            m = m.diff(axis=1).iloc[:, 1:]                  # first fortnight has nothing to compare with
        parts.append(m)
    if not parts:
        return pd.DataFrame()
    m = pd.concat(parts, axis=0) if len(parts) > 1 else parts[0]
    return m.groupby(level=0).sum(min_count=1).sort_index(axis=1)


def pct_table(hist: pd.DataFrame, m: pd.DataFrame):
    """Each fortnight's flow as % of the sector's AUC at the START of that fortnight (the AUC reading 10-20 days earlier).
    If that reading is not in the history, the AUC at the end of the fortnight is used. None if there is no AUC at all."""
    a = hist[hist["Kind"] == "auc"] if hist is not None and not hist.empty else pd.DataFrame()
    if a.empty or m.empty:
        return None
    auc = a.pivot_table(index="Sector", columns="Fortnight", values="Value", aggfunc="sum")
    dates = sorted(auc.columns)
    out = pd.DataFrame(np.nan, index=m.index, columns=m.columns)
    for c in m.columns:
        cd = pd.Timestamp(c)
        ref = next((d for d in reversed(dates) if 10 <= (cd - pd.Timestamp(d)).days <= 20), None)
        if ref is None and c in dates:
            ref = c
        if ref is None:
            continue
        base = auc[ref].reindex(m.index)
        out[c] = m[c] / base.where(base > 0) * 100
    return out


def _quadrant(x, ch) -> str:
    if pd.isna(x):
        return "Lagging"
    if pd.isna(ch):                                         # only one fortnight uploaded so far: sign of the flow only
        return "Leading" if x >= 0 else "Lagging"
    if x >= 0 and ch >= 0: return "Leading"
    if x < 0 and ch >= 0: return "Improving"
    if x >= 0 and ch < 0: return "Weakening"
    return "Lagging"


def rotation(hist: pd.DataFrame, window: int = 4) -> pd.DataFrame:
    """One row per sector. Latest / Previous / Change are amounts (unit of the file, Rs Cr for NSDL); the *_Pct columns
    are the same as % of the sector's AUC. When AUC is available (Basis == 'pct') the quadrant uses the percentages, so a
    big sector does not look 'Leading' just because it is big; otherwise it uses the amounts."""
    m = flows_table(hist)
    if m.empty or m.shape[1] == 0:
        return pd.DataFrame()
    cols = list(m.columns)
    latest_col = cols[-1]
    prev_col = cols[-2] if len(cols) >= 2 else None
    p = pct_table(hist, m)
    out = pd.DataFrame({"Sector": m.index})
    out["Latest"] = m[latest_col].values
    out["Previous"] = m[prev_col].values if prev_col else np.nan
    out["Change"] = out["Latest"] - out["Previous"]
    out["Latest_Pct"] = p[latest_col].values if p is not None else np.nan
    out["Previous_Pct"] = p[prev_col].values if (p is not None and prev_col) else np.nan
    out["Change_Pct"] = out["Latest_Pct"] - out["Previous_Pct"]
    out[f"Last_{window}"] = m[cols[-window:]].sum(axis=1, min_count=1).values
    out["Fortnights"] = m.notna().sum(axis=1).values
    use_pct = p is not None and out["Latest_Pct"].notna().sum() >= max(1, len(out) // 2)
    out["Basis"] = "pct" if use_pct else "amount"
    xc, cc = ("Latest_Pct", "Change_Pct") if use_pct else ("Latest", "Change")
    out["Quadrant"] = [_quadrant(x, c) for x, c in zip(out[xc], out[cc])]
    out["Latest_Date"] = latest_col
    return out.sort_values([cc, xc], ascending=False, na_position="last").reset_index(drop=True)


# ----------------------------------------------------------------------------- matching sector names
_ALIASES = {
    "fmcg": "fast moving consumer goods", "it": "information technology", "auto": "automobile and auto components",
    "automobile": "automobile and auto components", "banks": "financial services", "banking": "financial services",
    "bank": "financial services", "financials": "financial services", "finance": "financial services",
    "pharma": "healthcare", "pharmaceuticals": "healthcare", "health care": "healthcare",
    "oil gas": "oil gas and consumable fuels", "oil and gas": "oil gas and consumable fuels",
    "metals": "metals and mining", "metal": "metals and mining", "realty": "realty", "real estate": "realty",
    "telecom": "telecommunication", "capital goods": "capital goods", "infrastructure": "construction",
    "consumer goods": "fast moving consumer goods", "retail": "consumer services", "media": "media entertainment and publication",
    "cement": "construction materials", "textile": "textiles", "services": "services",
}


def norm_sector(name) -> str:
    s = str(name).lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return _ALIASES.get(s, s)


def match_sectors(app_sectors, upload_names) -> dict:
    """{app sector name: matching uploaded sector name, or None}. Direction is app -> upload on purpose: this app's own
    list can be finer (Metals and Mining separately) than the uploaded one (Metals & Mining), and every app sector
    should still find its group. Order: exact after normalising, containment, close spelling."""
    ups = [str(u) for u in upload_names]
    by_norm = {norm_sector(u): u for u in ups}
    out = {}
    for a in app_sectors:
        a = str(a)
        if not a or a in ("Unknown", "Other", "nan"):
            continue
        n = norm_sector(a)
        hit = by_norm.get(n)
        if hit is None:
            cont = [u for k, u in by_norm.items() if k and (k in n or n in k) and min(len(k), len(n)) >= 5]
            hit = cont[0] if len(cont) == 1 else None
        if hit is None:
            close = difflib.get_close_matches(n, list(by_norm), n=1, cutoff=0.72)
            hit = by_norm[close[0]] if close else None
        out[a] = hit
    return out


def app_sectors_by_upload(app_sectors, upload_names) -> dict:
    """{uploaded sector: [app sectors that belong to it]}"""
    groups: dict = {}
    for a, u in match_sectors(app_sectors, upload_names).items():
        if u is not None:
            groups.setdefault(u, []).append(a)
    return groups


def good_app_sectors(rot: pd.DataFrame, app_sectors) -> tuple:
    """(set of app sector names whose uploaded sector is Leading/Improving, uploaded sectors no app sector maps to)."""
    if rot is None or rot.empty:
        return set(), []
    groups = app_sectors_by_upload(list(app_sectors), rot.Sector.tolist())
    good_up = set(rot[rot.Quadrant.isin(["Leading", "Improving"])].Sector)
    good = {a for u in good_up for a in groups.get(u, [])}
    return good, [u for u in rot.Sector if u not in groups]


# ----------------------------------------------------------------------------- NSDL FPI fortnightly sector-wise report
_NET_RE = re.compile(r"net\s+invest\w*\s+([A-Za-z]+)\s+(\d{1,2})\s*-\s*(\d{1,2})\s*,?\s*(\d{4})", re.I)
_AUC_RE = re.compile(r"auc\s+as\s+on\s+(.+)", re.I)


def _cell(raw, i, j):
    try:
        v = raw.iat[i, j]
    except IndexError:
        return None
    return None if pd.isna(v) else v


def parse_nsdl(raw: pd.DataFrame):
    """Recognise the NSDL 'FPI fortnightly sector-wise' sheet. Layout (verified on five real files):
       row 0  block titles: 'AUC as on <date>' | 'Net Investment <Month d1-d2, yyyy>' (x2) | 'AUC as on <date>'
       row 1  currency of each half block: 'IN INR Cr.' then 'IN USD Mn'
       row 2  instrument groups (Equity, Debt, Hybrid, Mutual Funds, AIF), row 3 column names ('Sectors', 'Equity', ...)
       rows 4.. one sector per row, ending with 'Grand Total'.
    Returns {'raw', 'blocks': [{'kind','date','col','title'}], 'cats': {category: offset}, 'rows': [(row, sector)]} or None."""
    if raw is None or raw.shape[0] < 6 or raw.shape[1] < 8:
        return None
    hdr = sector_col = None
    for i in range(min(12, len(raw))):
        for j, c in enumerate(raw.iloc[i].tolist()):
            if isinstance(c, str) and c.strip().lower() == "sectors":
                hdr, sector_col = i, j
                break
        if hdr is not None:
            break
    if hdr is None:
        return None
    blocks, cur_row = [], None
    for i in range(hdr):
        if any(isinstance(c, str) and "INR" in c.upper() for c in raw.iloc[i].tolist()):
            cur_row = i
    for i in range(hdr):
        for j, c in enumerate(raw.iloc[i].tolist()):
            if j <= sector_col or not isinstance(c, str):
                continue
            m = _NET_RE.search(c)
            if m:
                d = pd.to_datetime(f"{m.group(3)} {m.group(1)} {m.group(4)}", errors="coerce")
                kind = "net"
            else:
                m = _AUC_RE.search(c)
                found = find_dates_in_text(m.group(1)) if m else []
                d, kind = (found[0] if found else pd.NaT), "auc"
            if m and pd.notna(d):
                if cur_row is not None and "USD" in str(_cell(raw, cur_row, j) or "").upper():
                    continue                                # only the INR half is used
                blocks.append({"kind": kind, "date": pd.Timestamp(d).normalize(), "col": j, "title": re.sub(r"\s+", " ", c).strip()})
    if not blocks:
        return None
    blocks.sort(key=lambda b: b["col"])
    j0 = blocks[0]["col"]
    if cur_row is not None:
        nxt = [j for j in range(j0 + 1, raw.shape[1]) if _cell(raw, cur_row, j) is not None]
        width = (nxt[0] - j0) if nxt else raw.shape[1] - j0
    else:
        width = (blocks[1]["col"] - j0) if len(blocks) > 1 else raw.shape[1] - j0
    cats, group = {}, ""
    for off in range(width):
        g_ = _cell(raw, hdr - 1, j0 + off) if hdr >= 1 else None
        if g_ is not None:
            group = str(g_).strip()
        lab = str(_cell(raw, hdr, j0 + off) or "").strip()
        if not lab:
            continue
        name = lab
        if group.lower().startswith("mutual") and not lab.lower().startswith("mutual"):
            name = f"Mutual Funds - {lab}"
        if lab.lower() == "total":
            name = "Total"
        if name in cats:
            name = f"{name} ({off})"
        cats[name] = off
    rows = []
    for i in range(hdr + 1, len(raw)):
        v = _cell(raw, i, sector_col)
        name = clean_sector_name(v) if v is not None else ""
        if not name:
            if rows:
                break
            continue
        if _TOTAL_RE.match(name):
            break
        rows.append((i, name))
    if not rows or not cats:
        return None
    return {"raw": raw, "blocks": blocks, "cats": cats, "rows": rows, "layout": "nsdl", "sector_col": sector_col, "hdr": hdr}


def nsdl_describe(parsed: dict) -> str:
    net = [b["date"] for b in parsed["blocks"] if b["kind"] == "net"]
    auc = [b["date"] for b in parsed["blocks"] if b["kind"] == "auc"]
    f = lambda ds: ", ".join(d.strftime("%d %b %Y") for d in sorted(ds))
    return f"fortnights ending {f(net)}; AUC on {f(auc)}"


def col_letter(j: int) -> str:
    """0-based column index -> Excel letters (0 -> A, 26 -> AA, 50 -> AY)."""
    j, out = int(j), ""
    while True:
        j, r = divmod(j, 26)
        out = chr(65 + r) + out
        if j == 0:
            return out
        j -= 1


def nsdl_long(parsed: dict, category: str = "Equity", skip_non_sectors: bool = True, file_name: str = "") -> pd.DataFrame:
    """Long rows (Fortnight, Sector, Value, Kind, Source) for one instrument category: Kind 'flow' for each Net Investment
    block, 'auc' for each AUC block. Sovereign / Others / totals are left out (they are not stock sectors). Source says
    exactly where each number sits in the Excel: file | block title | IN INR Cr. | category | cell (e.g. AY5)."""
    cols = HISTORY_COLS + ["Source"]
    if not parsed or category not in parsed["cats"]:
        return pd.DataFrame(columns=cols)
    off, raw, out = parsed["cats"][category], parsed["raw"], []
    for b in parsed["blocks"]:
        for i, name in parsed["rows"]:
            if skip_non_sectors and name.strip().lower() in NON_SECTORS:
                continue
            v = _num(raw.iat[i, b["col"] + off])
            if not np.isnan(v):
                out.append({"Fortnight": b["date"].strftime("%Y-%m-%d"), "Sector": name, "Value": v,
                            "Kind": "flow" if b["kind"] == "net" else "auc",
                            "Source": f"{file_name or 'file'} | {b['title']} | IN INR Cr. | {category} | "
                                      f"{col_letter(b['col'] + off)}{i + 1}"})
    if not out:
        return pd.DataFrame(columns=cols)
    return (pd.DataFrame(out).groupby(["Fortnight", "Sector", "Kind"], as_index=False)
            .agg(Value=("Value", "sum"), Source=("Source", "first")))[cols]


def nsdl_provenance(parsed: dict, category: str = "Equity", file_name: str = "") -> pd.DataFrame:
    """What exactly was read, block by block, with a check against the file's own 'Grand Total' row."""
    cols = ["File", "Block in the file", "Used as", "Excel column", "Sector rows", "Sectors add up to", "File's Grand Total", "Check"]
    if not parsed or category not in parsed["cats"]:
        return pd.DataFrame(columns=cols)
    off, raw = parsed["cats"][category], parsed["raw"]
    rows = parsed["rows"]
    sc = parsed.get("sector_col", 1)
    total_row = None
    for i in range(rows[-1][0] + 1, min(len(raw), rows[-1][0] + 4)):
        v = _cell(raw, i, sc)
        if v is not None and _TOTAL_RE.match(clean_sector_name(v)):
            total_row = i
            break
    out = []
    for b in parsed["blocks"]:
        j = b["col"] + off
        vals = [_num(raw.iat[i, j]) for i, _n in rows]
        ssum = float(np.nansum(vals))
        grand = _num(raw.iat[total_row, j]) if total_row is not None else np.nan
        ok = (not np.isnan(grand)) and abs(ssum - grand) <= max(5.0, abs(grand) * 0.001)
        out.append({"File": file_name, "Block in the file": b["title"],
                    "Used as": "Fortnight net flow (₹ Cr)" if b["kind"] == "net" else "Assets under custody (₹ Cr)",
                    "Excel column": col_letter(j), "Sector rows": f"{rows[0][0] + 1} to {rows[-1][0] + 1}",
                    "Sectors add up to": round(ssum, 1),
                    "File's Grand Total": None if np.isnan(grand) else round(grand, 1),
                    "Check": "OK" if ok else ("no total row" if np.isnan(grand) else "DIFFERENT")})
    return pd.DataFrame(out, columns=cols)


_PERIOD_RE = re.compile(r"net\s+investment\s+(.+)", re.I)


def sector_detail(hist: pd.DataFrame, sector: str):
    """Everything saved for one NSDL sector, newest first: (fortnights table, months table).
    Fortnights: period, ending date, net ₹ Cr, % of AUC, AUC, run of buying fortnights and its running total, Excel source.
    Months: net ₹ Cr per calendar month and whether both fortnights are in the data."""
    fcols = ["Period", "Fortnight_end", "Net_Cr", "Pct_AUC", "AUC_Cr", "In_a_row", "Running_Cr", "Source"]
    mcols = ["Month", "Net_Cr", "Pct_AUC", "Fortnights", "Complete"]
    m = flows_table(hist)
    if m.empty or sector not in m.index:
        return pd.DataFrame(columns=fcols), pd.DataFrame(columns=mcols)
    row = m.loc[sector].dropna()
    pct = pct_table(hist, m)
    prow = pct.loc[sector] if pct is not None and sector in pct.index else pd.Series(dtype=float)
    a = hist[(hist.Kind == "auc") & (hist.Sector == sector)]
    a_dates = [pd.Timestamp(d) for d in a.Fortnight]
    src = {}
    for _, r in hist[(hist.Kind == "flow") & (hist.Sector == sector)].iterrows():
        src[r.Fortnight] = str(r.get("Source", "") or "")
    rows, streak, running = [], 0, 0.0
    for d, v in row.items():                                   # oldest -> newest, so the run can be counted
        streak, running = (streak + 1, running + float(v)) if v > 0 else (0, 0.0)
        sd = src.get(d, "")
        parts = sd.split(" | ")
        title = parts[1] if len(parts) > 1 else ""
        mt = _PERIOD_RE.search(title)
        near = [(abs((pd.Timestamp(d) - x).days), x) for x in a_dates if abs((pd.Timestamp(d) - x).days) <= 20]
        auc = float(a.loc[a.Fortnight == min(near)[1].strftime("%Y-%m-%d"), "Value"].iloc[0]) if near else np.nan
        rows.append({"Period": (mt.group(1).strip() if mt else ""), "Fortnight_end": d, "Net_Cr": round(float(v), 1),
                     "Pct_AUC": round(float(prow.get(d, np.nan)), 2) if d in prow.index and pd.notna(prow.get(d)) else np.nan,
                     "AUC_Cr": round(auc, 0) if np.isfinite(auc) else np.nan, "In_a_row": streak,
                     "Running_Cr": round(running, 1), "Source": sd})
    f = pd.DataFrame(rows, columns=fcols).iloc[::-1].reset_index(drop=True)
    g = f.assign(_m=pd.to_datetime(f.Fortnight_end).dt.to_period("M"))
    mo = (g.groupby("_m").agg(Net_Cr=("Net_Cr", "sum"), Pct_AUC=("Pct_AUC", "sum"), Fortnights=("Net_Cr", "size"))
          .sort_index(ascending=False).reset_index())
    mo["Month"] = mo["_m"].dt.strftime("%b %Y")
    mo["Net_Cr"] = mo["Net_Cr"].round(1)
    mo["Pct_AUC"] = mo["Pct_AUC"].round(2)
    mo["Complete"] = np.where(mo.Fortnights >= 2, "Both fortnights", "Only 1 of 2 fortnights in your data")
    return f, mo[mcols]
