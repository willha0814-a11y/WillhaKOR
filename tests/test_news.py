"""뉴스 필터 테스트 (인터넷 없이 가짜 기사)."""
from monitor import news as nw

NOW = 1_765_000_000
CFG = {"min_score": 4, "quiet_min_score": 6, "strong_score": 6, "max_age_minutes": 90,
       "max_per_run": 3, "max_per_day": 10, "story_cooldown_hours": 12, "move_pct": 1.5, "move_big_pct": 3}

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Bybit hacked, $1.4B in ETH drained from cold wallet</title><link>https://x/1</link>
<pubDate>Mon, 01 Dec 2025 05:40:00 GMT</pubDate></item>
<item><title>Bitcoin price prediction: could BTC hit $150K?</title><link>https://x/2</link>
<pubDate>Mon, 01 Dec 2025 05:41:00 GMT</pubDate></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>SEC sues Binance over unregistered securities - Reuters</title>
<link href="https://g/1"/><updated>2025-12-01T05:30:00Z</updated></entry></feed>"""


def it(title, src, ago_min=10, macro=False, i=None):
    return {"id": i or f"{src}-{title}"[:40], "title": title, "link": "https://x", "source": src,
            "ts": NOW - ago_min * 60, "macro": macro}


def test_parse_rss_and_atom():
    a = nw.parse_feed(RSS, "CoinDesk")
    assert len(a) == 2 and a[0]["source"] == "CoinDesk" and a[0]["ts"]
    b = nw.parse_feed(ATOM, "Google 뉴스")
    assert b[0]["source"] == "Reuters" and b[0]["title"].startswith("SEC sues Binance")


def test_score_big_vs_noise():
    assert nw.score_title("Bybit hacked, $1.4B in ETH drained from cold wallet")[0] >= 4
    assert nw.score_title("SEC sues Binance over unregistered securities")[0] >= 4
    assert nw.score_title("Fed cuts interest rates by 50 basis points in emergency meeting")[0] >= 4
    assert nw.score_title("Bitcoin price prediction: could BTC hit $150K?")[0] <= 0
    assert nw.score_title("Top 5 altcoins to watch this week")[0] <= 0
    # 거시 피드는 거시 사건만
    assert nw.score_title("Coinbase launches new app feature", macro=True)[0] == 0


def test_first_run_seeds_without_sending():
    st = {}
    items = [it("Bybit hacked, $1.4B drained from exchange cold wallet", "CoinDesk")]
    assert nw.pick(items, st, NOW, CFG) == []
    assert st["news"]["seen"]


def test_sends_big_news_once_and_skips_noise():
    st = {"news": {"seen": [], "sent": []}}
    items = [
        it("Bybit hacked, $1.4B drained from exchange cold wallet", "CoinDesk"),
        it("Bybit exchange hacked as $1.4B drained from cold wallet", "The Block"),
        it("Bitcoin price prediction: could BTC hit $150K?", "Cointelegraph"),
        it("Binance adds new trading pairs", "Decrypt"),
    ]
    out = nw.pick(items, st, NOW, CFG)
    assert len(out) == 1 and "hacked" in out[0]["title"] and out[0]["others"] == 1
    # 같은 사건 다른 매체 기사가 나중에 와도 재발송 안 함
    later = items + [it("Bybit hacked: $1.4B drained from cold wallet, CEO says", "Decrypt", 5, i="new")]
    assert nw.pick(later, st, NOW + 900, CFG) == []


def test_old_news_ignored_and_price_move_bonus():
    st = {"news": {"seen": [], "sent": []}}
    old = [it("Bybit hacked, $1.4B drained from cold wallet", "CoinDesk", ago_min=200)]
    assert nw.pick(old, st, NOW, CFG) == []
    # 3점짜리(ETF 거절) 단독 기사: 평소엔 미달, 1시간 -3% 급변 중이면 발송
    one = [it("SEC rejects spot Solana ETF applications", "CoinDesk", i="etf")]
    assert nw.pick(one, {"news": {"seen": [], "sent": []}}, NOW, CFG) == []
    assert len(nw.pick(one, {"news": {"seen": [], "sent": []}}, NOW, CFG, move_1h_pct=-3.2)) == 1


def test_quiet_hours_higher_bar_and_format():
    item = [it("SEC sues Binance over unregistered securities", "Reuters", i="s")]
    assert nw.pick(item, {"news": {"seen": [], "sent": []}}, NOW, CFG, quiet=True) == []
    out = nw.pick(item, {"news": {"seen": [], "sent": []}}, NOW, CFG)
    msg = nw.fmt(out[0], NOW, 98_450, -1.2)
    assert "BTC 뉴스" in msg and "Reuters" in msg and "98,450" in msg and "-1.2%" in msg
