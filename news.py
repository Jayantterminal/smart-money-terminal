"""Free headlines from the Google News RSS feed. Needs no key. Only title, source, age and the link are used."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import requests

_UA = "Mozilla/5.0 (compatible; SmartMoneyTerminal/1.0)"


def feed_url(query: str, days: int = 7) -> str:
    return f"https://news.google.com/rss/search?q={quote(f'{query} when:{days}d')}&hl=en-IN&gl=IN&ceid=IN:en"


def parse_rss(xml_text: str, limit: int = 10) -> list:
    """[{title, source, link, published (aware datetime or None)}] newest first, duplicates removed."""
    root = ET.fromstring(xml_text)
    out, seen = [], set()
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src = (it.findtext("source") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3].strip()
        elif " - " in title and not src:
            title, src = title.rsplit(" - ", 1)
        key = re.sub(r"\W+", " ", title.lower())[:80]
        if not title or not link.startswith("http") or key in seen:
            continue
        seen.add(key)
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate") or "")
            pub = pub if pub.tzinfo else pub.replace(tzinfo=timezone.utc)
        except Exception:
            pub = None
        out.append({"title": title, "source": src, "link": link, "published": pub})
    out.sort(key=lambda x: x["published"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return out[:limit]


def fetch_news(query: str, limit: int = 10, days: int = 7) -> list:
    """Raises when the feed cannot be read, so a failure is never cached as 'no news'."""
    r = requests.get(feed_url(query, days), headers={"User-Agent": _UA}, timeout=12)
    r.raise_for_status()
    return parse_rss(r.text, limit)


def age_text(pub, now=None) -> str:
    if pub is None:
        return ""
    s = ((now or datetime.now(timezone.utc)) - pub).total_seconds()
    if s < 3600:
        return f"{max(1, int(s // 60))} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} d ago"


def clean_company(name: str) -> str:
    """'PVR INOX Ltd.' -> 'PVR INOX' for a news search."""
    return re.sub(r"\b(limited|ltd|pvt|private)\b\.?", "", str(name), flags=re.I).strip(" .,")
