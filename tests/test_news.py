from datetime import datetime, timezone

import news as NW
from test_app_real_streamlit import _run, _texts
from test_app_smoke import snap_env  # noqa: F401
from test_daily_job import job_env  # noqa: F401

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Nifty ends higher on bank buying - Mint</title><link>https://example.com/a</link>
<pubDate>Wed, 23 Dec 2026 08:00:00 GMT</pubDate><source url="https://mint.com">Mint</source></item>
<item><title>Nifty ends higher on bank buying - Mint</title><link>https://example.com/dup</link>
<pubDate>Wed, 23 Dec 2026 07:00:00 GMT</pubDate><source url="https://mint.com">Mint</source></item>
<item><title>FPIs sell IT stocks - Reuters</title><link>https://example.com/b</link>
<pubDate>Wed, 23 Dec 2026 09:30:00 GMT</pubDate><source url="https://reuters.com">Reuters</source></item>
<item><title>No link</title><link></link></item></channel></rss>"""


def test_parse_rss_dedupes_orders_and_strips_source():
    it = NW.parse_rss(RSS)
    assert [x["title"] for x in it] == ["FPIs sell IT stocks", "Nifty ends higher on bank buying"]
    assert it[0]["source"] == "Reuters"
    now = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)
    assert NW.age_text(it[0]["published"], now) == "30 min ago" and NW.age_text(it[1]["published"], now) == "2 h ago"
    assert NW.clean_company("PVR INOX Ltd.") == "PVR INOX"


def test_merged_feed_adds_broker_sites_and_dedupes(monkeypatch):
    asked = []

    def fake(q, limit=10, days=7):
        asked.append(q)
        return NW.parse_rss(RSS)
    monkeypatch.setattr(NW, "fetch_news", fake)
    out = NW.fetch_merged("IT sector", 10)
    assert len(out) == 2 and len(asked) == 3
    assert any("site:groww.in" in q for q in asked) and any("site:moneycontrol.com" in q for q in asked)
    many = NW.fetch_many(["a", "b"], 4)
    assert set(many) == {"a", "b"} and all(len(v) == 2 for v in many.values())
    monkeypatch.setattr(NW, "fetch_news", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    assert NW.fetch_many(["a"], 4) == {"a": None}


def test_news_page_renders_and_survives_a_failed_feed(snap_env, monkeypatch):
    monkeypatch.setattr(NW, "fetch_news", lambda q, limit=10, days=7: NW.parse_rss(RSS))
    import streamlit as st
    st.cache_data.clear()
    at = _run(monkeypatch, nav="News")
    assert not at.exception, [e.value for e in at.exception]
    assert "FPIs sell IT stocks" in _texts(at)

    def boom(*a, **k):
        raise OSError("blocked")
    monkeypatch.setattr(NW, "fetch_news", boom)
    import streamlit as st
    st.cache_data.clear()
    at = _run(monkeypatch, nav="News")
    assert not at.exception, [e.value for e in at.exception]
    assert "could not be loaded" in _texts(at)


def test_screener_about_is_found_in_either_layout():
    import extdata as X
    a = '<div class="sub show-more-box about" style="x"><p>ABC makes <b>garments</b> for export.</p></div>'
    b = '<div class="company-profile"><div class="flex"><p>XYZ runs hospitals.</p></div></div>'
    assert X.parse_screener(a)["about"] == "ABC makes garments for export."
    assert X.parse_screener(b)["about"] == "XYZ runs hospitals."


def test_more_button_adds_headlines_and_sector_news_is_filtered(snap_env, monkeypatch):
    items = "".join(f"<item><title>Auto stocks rally, day {i} - Mint</title><link>https://e.com/{i}</link>"
                    f"<pubDate>Wed, 23 Dec 2026 0{i}:00:00 GMT</pubDate><source url='x'>Mint</source></item>" for i in range(1, 8))
    items += "<item><title>Unrelated cricket news - ESPN</title><link>https://e.com/c</link><source url='x'>ESPN</source></item>"
    rss = f"<rss><channel>{items}</channel></rss>"
    monkeypatch.setattr(NW, "fetch_news", lambda q, limit=10, days=7: NW.parse_rss(rss, limit))
    import streamlit as st
    st.cache_data.clear()
    at = _run(monkeypatch, nav="News")
    assert not at.exception, [e.value for e in at.exception]
    assert "Unrelated cricket news" not in _texts(at)           # no sector keyword in it
    more = [b for b in at.button if str(b.key).startswith("morebtn_sec_")]
    assert more, "a sector with more than 4 headlines must offer More"
    more[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
