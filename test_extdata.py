import extdata as X

SCREENER_HTML = """
<ul id="top-ratios">
 <li class="flex flex-space-between" data-source="default"><span class="name">Market Cap</span>
   <span class="nowrap value">₹ <span class="number">1,58,719</span> Cr.</span></li>
 <li><span class="name">Stock P/E</span><span class="nowrap value"><span class="number">59.6</span></span></li>
 <li><span class="name">High / Low</span><span class="nowrap value">₹ <span class="number">54,420</span> / <span class="number">28,610</span></span></li>
 <li><span class="name">ROCE</span><span class="nowrap value"><span class="number">21.5</span> %</span></li>
</ul>
<div class="pros"><p class="title">Pros</p><ul><li>Company is almost debt free.</li><li>Healthy dividend payout of 49.4%</li></ul></div>
<div class="cons"><p class="title">Cons</p><ul><li>Stock is trading at 20.7 times its book value</li></ul></div>
"""


def test_parse_screener_ratios_pros_cons():
    d = X.parse_screener(SCREENER_HTML)
    r = dict(d["ratios"])
    assert r["Market Cap"] == "₹ 1,58,719 Cr."
    assert r["Stock P/E"] == "59.6"
    assert r["High / Low"] == "₹ 54,420 / 28,610"
    assert r["ROCE"] == "21.5 %"
    assert d["pros"] == ["Company is almost debt free.", "Healthy dividend payout of 49.4%"]
    assert d["cons"] == ["Stock is trading at 20.7 times its book value"]


def test_parse_screener_text_fallback_and_garbage():
    d = X.parse_screener("<html><body>Market Cap ₹ 82,600 Cr. Stock P/E 40.8 ROE 16.0 %</body></html>")
    assert dict(d["ratios"])["Market Cap"].startswith("₹ 82,600")
    assert X.parse_screener("<html>login required</html>") == {}
    assert X.parse_screener("") == {}


def test_tradingview_parse_and_rating_labels():
    js = {"data": [{"s": "NSE:BOSCHLTD", "d": [0.62, 0.7, 0.3, 61.2, 28.0, 52000.5, 41000.0, 59100.0, 59.6, 1.5e12]}]}
    d = X.parse_tradingview(js)
    assert d["rating"] == "Strong buy" and d["ma_rating"] == "Strong buy" and d["osc_rating"] == "Buy"
    assert d["rsi"] == 61.2 and d["sma200"] == 41000.0
    assert X.parse_tradingview({"data": []}) == {}
    assert [X.rating_label(x) for x in (0.5, 0.1, 0, -0.2, -0.6, None)] == \
        ["Strong buy", "Buy", "Neutral", "Sell", "Strong sell", "-"]


def test_tickertape_slug_found_in_any_json_shape():
    js = {"success": True, "data": {"items": [{"ticker": "BOSCH", "slug": "/stocks/x-1"},
                                              {"ticker": "BOSCHLTD", "slug": "/stocks/bosch-BOSH", "sid": "BOSH"}]}}
    assert X.find_tickertape_slug(js, "BOSCHLTD") == "/stocks/bosch-BOSH"
    assert X.find_tickertape_slug(js, "NOPE") is None
    assert "tickertape.in" in X.tickertape_fallback_url("BOSCHLTD", "Bosch Ltd")


def test_fetch_all_raises_when_everything_fails(monkeypatch):
    monkeypatch.setattr(X, "fetch_screener", lambda s: {})
    monkeypatch.setattr(X, "fetch_tradingview", lambda s: {})
    monkeypatch.setattr(X, "fetch_tickertape_url", lambda s: "")
    import pytest
    with pytest.raises(RuntimeError):
        X.fetch_all("TCS")
    monkeypatch.setattr(X, "fetch_tickertape_url", lambda s: "https://www.tickertape.in/stocks/tcs-TCS")
    assert X.fetch_all("TCS")["tickertape_url"].endswith("TCS")
