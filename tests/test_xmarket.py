"""시장 간 참고값(CME 베이시스·코인베이스 프리미엄·매크로) 오프라인 테스트: python -m tests.test_xmarket"""
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

from monitor import main as mn
from monitor import xmarket as xm

NOW = int(datetime(2026, 12, 17, 1, 30, tzinfo=timezone.utc).timestamp())   # 12/16 20:30 ET


def test_expiry_and_pick():
    assert xm.cme_expiry(2026, 12) == date(2026, 12, 24)       # 마지막 금요일 12/25 성탄 → 12/24
    assert xm.cme_expiry(2027, 1) == date(2027, 1, 29)
    assert xm.cme_expiry(2027, 2) == date(2027, 2, 26)
    sym, exp, days = xm.pick_contract(date(2026, 12, 17))     # 12월물 7일 남음 → 1월물
    assert sym == "BTCF27.CME" and exp == date(2027, 1, 29) and days == 43
    sym, _, days = xm.pick_contract(date(2026, 12, 1))
    assert sym == "BTCZ26.CME" and days == 23


def test_basis_change():
    p, ann = xm.basis(45070, 44814, 43)
    assert round(p, 3) == 0.571 and round(ann, 1) == 4.8
    assert xm.basis(None, 44814, 43) == (None, None)
    bars = [{"t": i * 3600, "c": 100 + i} for i in range(30)]
    assert xm.change(bars) == (129, 105)
    assert xm.at_or_before(bars, -1) is None


def fake_get(url, params=None, tries=2):
    hrs = [NOW - NOW % 3600 - 3600 * k for k in range(29, -1, -1)]
    if "finance.yahoo" in url:
        sym = url.rsplit("/", 1)[1]
        base = {"BTCF27.CME": 45000, "DX-Y.NYB": 106, "%5ETNX": 4.9, "^TNX": 4.9, "NQ=F": 26000}.get(sym, 1)
        closes = [base * (1 + 0.001 * i) for i in range(len(hrs))]
        return {"chart": {"result": [{"timestamp": hrs, "indicators": {"quote": [{"close": closes}]},
                                      "meta": {"regularMarketPrice": closes[-1], "regularMarketTime": hrs[-1]}}]}}
    if "USDT-USD" in url:
        return [[t, 0, 0, 0, 0.999, 1] for t in reversed(hrs)]
    if "BTC-USD/candles" in url:
        return [[t, 0, 0, 0, 44800.0, 1] for t in reversed(hrs)]
    if "binance.vision" in url:
        raise RuntimeError("451")                               # 바이낸스 실패 → OKX 대체
    if "okx.com/api/v5/market/candles" in url:
        return {"data": [[str(t * 1000), "0", "0", "0", "44880", "1"] for t in reversed(hrs)]}
    raise AssertionError(url)


def test_collect_render():
    orig = xm._get
    xm._get = fake_get
    try:
        x = xm.collect(NOW)
    finally:
        xm._get = orig
    assert x["errors"] == [], x["errors"]
    c, p, m = x["cme"], x["premium"], x["macro"]
    assert c["symbol"] == "BTCF27" and c["days"] == 43 and not c["stale"] and c["ann_24h_ago"] is not None
    assert p["src"] == "OKX" and round(p["raw_pct"], 3) == round((44800 / 44880 - 1) * 100, 3)
    assert round(p["adj_pct"], 3) == round((44800 / (44880 * 0.999) - 1) * 100, 3)
    assert m["dxy"]["v"] > m["dxy"]["prev"] and m["nq"]["prev"] is not None
    lines = xm.render(x)
    assert lines[0].startswith("- CME 베이시스(BTCF27, 만기 01/29 · 43일)") and "연 +" in lines[0]
    assert "코인베이스 프리미엄(vs OKX" in lines[1] and "보정 전" in lines[1]
    assert lines[2].startswith("- 매크로: 달러 인덱스") and "bp)" in lines[2]
    # 요약(render_flows)에 '수급 기준' 다음 줄로 붙는다
    fl = {"ts": NOW, "okx": {"funding_8h_pct": 0.0058, "ls_ratio": 2.72}, "xmkt": x}
    out = mn.render_flows(fl)
    assert "수급 기준" in out[0] and out[1].startswith("- CME 베이시스")


def test_cme_spot_time_match():
    """선물 체결이 10분 늦으면 지금 현물이 아니라 그 시각 현물과 비교한다."""
    fut_t = NOW - 600
    orig = xm._get

    def fake(url, params=None, tries=2):
        if "finance.yahoo" in url:
            return {"chart": {"result": [{"timestamp": [fut_t], "indicators": {"quote": [{"close": [49810.0]}]},
                                          "meta": {"regularMarketPrice": 49810.0, "regularMarketTime": fut_t}}]}}
        if (params or {}).get("granularity") == 300:
            return [[t, 0, 0, 0, 49500.0 if t <= fut_t else 48700.0, 1] for t in range(NOW, NOW - 3600, -300)]
        raise AssertionError(url)
    xm._get = fake
    try:
        c = xm.cme(NOW, [{"t": NOW - 1800, "c": 48700.0}])
        assert c["spot"] == 49500.0 and round(c["basis_pct"], 2) == 0.63
        xm._get = lambda url, params=None, tries=2: fake(url, params) if "yahoo" in url else (_ for _ in ()).throw(RuntimeError("x"))
        assert xm.cme(NOW, [{"t": NOW - 1800, "c": 48700.0}])["spot"] == 48700.0      # 실패하면 기존 방식
    finally:
        xm._get = orig


def test_yahoo_empty_bars():
    """봉이 비면(quote [{}]) 30분봉 → 현재가 순으로 대체하고, 오래된 값은 정지로 표시한다."""
    orig, spot = xm._get, [{"t": NOW - 3600 * k, "c": 48700.0} for k in range(30, 0, -1)]

    def fake(meta, half=False):
        def f(url, params=None, tries=2):
            if "finance.yahoo" not in url:
                return [[t, 0, 0, 0, 48700.0, 1] for t in range(NOW, NOW - 90000, -300)]
            if half and params["interval"] == "30m":
                ts = [NOW - NOW % 3600 - 1800 * k for k in range(60, 0, -1)]
                return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{"close": [49000.0] * 60}]}, "meta": meta}]}}
            return {"chart": {"result": [{"indicators": {"quote": [{}]}, "meta": meta}]}}
        return f
    try:
        live = {"regularMarketPrice": 49000.0, "regularMarketTime": NOW - 600}
        xm._get = fake(live)
        c = xm.cme(NOW, spot)
        assert c["fut"] == 49000.0 and not c["stale"] and c["ann_pct"] and c["ann_24h_ago"] is None
        assert xm.render({"cme": c})[0].startswith("- CME 베이시스")
        xm._get = fake(live, half=True)
        assert xm.cme(NOW, spot)["ann_24h_ago"] is not None
        xm._get = fake({"regularMarketPrice": 49000.0, "regularMarketTime": NOW - 86400})
        assert xm.cme(NOW, spot)["stale"] and xm.macro(NOW)["nq"] is None
        xm._get = fake({})
        assert any("시세 없음" in e for e in xm.collect(NOW)["errors"])
    finally:
        xm._get = orig


def test_mark_frozen():
    mk = lambda fut, stale=False: {"cme": {"symbol": "BTCF27", "fut": fut, "spot": 48417, "stale": stale}}  # noqa: E731
    for cur, prev, gap, want in ((mk(49810), mk(49810), 3600, True),          # 12/24 조기 폐장 실제 값
                                 (mk(49810), mk(49810, True), 600, True),     # 정지 유지
                                 (mk(49810), mk(49810), 600, False),          # 간격이 짧으면 판단하지 않음
                                 (mk(48600), mk(49810, True), 3600, False)):  # 가격이 바뀌면 해제
        xm.mark_frozen(cur, prev, gap)
        assert cur["cme"]["stale"] is want
    xm.mark_frozen(None, None, 3600)
    xm.mark_frozen({}, mk(1), 3600)


def test_track_history():
    """매시간 누적 → 24시간 전 비교. 정지·중복은 저장하지 않고, 다른 월물·먼 시각과는 비교하지 않는다."""
    def c(t, ann, sym="BTCF27", stale=False):
        return {"cme": {"symbol": sym, "days": 29, "fut": 50000.0, "spot": 49800.0, "basis_pct": 0.4, "ann_pct": ann,
                        "ann_24h_ago": None, "stale": stale, "fut_time": t}}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "cme_basis.csv"
        xm.track({}, p)
        xm.track(None, p)
        assert not p.exists()                                          # 기록도 값도 없으면 아무것도 안 함
        for k in range(24):
            xm.track(c(NOW + 3600 * k, 5 + k / 10), p)
        xm.track(c(NOW + 3600 * 23, 9), p)                             # 같은 체결 시각 중복
        xm.track(c(NOW + 3600 * 24, 9, stale=True), p)                 # 정지
        assert len(xm.read_hist(p)) == 24
        x = c(NOW + 3600 * 24, 7.5)
        xm.track(x, p)
        assert x["cme"]["ann_24h_ago"] == 5.0 and len(xm.read_hist(p)) == 25
        x = c(NOW + 3600 * 25, 7.5, sym="BTCG27")
        xm.track(x, p)
        assert x["cme"]["ann_24h_ago"] is None                         # 월물 교체
        x = c(NOW + 86400 * 4, 7.5)
        xm.track(x, p)
        assert x["cme"]["ann_24h_ago"] is None                         # 휴장 등으로 24시간 전 기록 없음
        x = {"errors": ["cme(x)"]}
        xm.track(x, p)
        line = xm.render(x)[0]
        assert "확인 불가 · 마지막 저장" in line and "판단 제외" in line and "cme" not in x


def test_partial_failure():
    orig = xm._get
    xm._get = lambda url, params=None, tries=2: (_ for _ in ()).throw(RuntimeError("down"))
    try:
        x = xm.collect(NOW)
    finally:
        xm._get = orig
    assert "cme" not in x and "premium" not in x and x["macro"] == {"dxy": None, "us10y": None, "nq": None}
    assert any(e.startswith("현물") for e in x["errors"])
    assert xm.render(x)[-1].startswith("- 시장 간 조회 실패")
    assert xm.render({}) == []


if __name__ == "__main__":
    test_expiry_and_pick()
    test_basis_change()
    test_collect_render()
    test_cme_spot_time_match()
    test_yahoo_empty_bars()
    test_mark_frozen()
    test_track_history()
    test_partial_failure()
    print("ok")
