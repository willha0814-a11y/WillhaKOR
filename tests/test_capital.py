"""자금·기관 참고값과 거래소별 청산·시장가 오프라인 테스트: python -m tests.test_capital"""
from monitor import capital as cp
from monitor import liquidity as lq
from monitor import main as mn

DAY = 86400
COT = {"report_date_as_yyyy_mm_dd": "2026-12-21T00:00:00.000", "asset_mgr_positions_long": "3952", "asset_mgr_positions_short": "2066",
       "lev_money_positions_long": "4237", "lev_money_positions_short": "9510", "change_in_asset_mgr_long": "-598",
       "change_in_asset_mgr_short": "453", "change_in_lev_money_long": "-2228", "change_in_lev_money_short": "103"}


def test_stable_cot_render():
    rows = [{"date": str(i * DAY), "totalCirculatingUSD": {"peggedUSD": 100e9 + i * 1e9}} for i in range(41)]
    s = cp.parse_stable(rows + [{"date": str(99 * DAY), "totalCirculatingUSD": {}}])     # 빈 행은 무시
    assert s["usd"] == 140e9 and s["chg7"] == round((140 / 133 - 1) * 100, 2) and s["chg30"] == round((140 / 110 - 1) * 100, 2)
    assert cp.parse_stable(rows[-2:])["chg7"] is None
    c = cp.parse_cot([{**COT, "report_date_as_yyyy_mm_dd": "2026-12-14T00:00:00.000"}, COT])
    assert c["date"] == "2026-12-21" and c["am"]["net"] == 1886 and c["am"]["chg"] == -1051
    assert c["lev"]["net"] == -5273 and c["lev"]["chg"] == -2331
    L = mn.render_flows({"ts": 0, "stable": s, "cot": c})
    assert L[0].startswith("- 스테이블코인 공급") and "$140.0B · 7일 +5.3% · 30일 +27.3%" in L[0]
    assert "자산운용사 순 +1,886(전주 대비 -1,051" in L[1] and "헤지펀드 순 -5,273" in L[1]
    assert cp.render({}) == []


def test_multi_exchange():
    now = 100 * 3600
    row = lambda h, lg, sh: {"time": now - h * 3600, "long_liq_usd_new": lg, "short_liq_usd_new": sh, "long_taker_size": 3, "short_taker_size": 1}  # noqa: E731
    g = lq.parse_gate([row(9, 9e9, 9e9), row(3, 1e6, 2e6), row(0, 5e5, 0)], now)
    assert g == {"long": 1500000, "short": 2000000, "buy": 0.75}
    m = lq.multi_exchange(g, 0.52, {"long_4h": 6e6, "short_4h": 2e6}, {"buy_4h": 0.456})
    assert (m["liq_long_4h"], m["liq_short_4h"]) == (7.5e6, 4e6)
    L = lq.render({"multi": m, "errors": []}, None, None)
    assert L == ["- 청산 합계(OKX+게이트) 4h 롱 $7.50M·숏 $4.00M", "- 시장가 매수 비중 4h(거래소별) OKX 45.6% · 비트겟 52.0% · 게이트 75.0%"]
    assert lq.render({"multi": lq.multi_exchange(None, None, {"long_4h": 1, "short_4h": 1}, None), "errors": []}, None, None) == []


def test_collect_keeps_score_inputs():
    """게이트·비트겟이 실패해도 OKX 기반 값은 그대로다."""
    import tempfile
    now = 1_800_000_000

    def get(url, params=None, tries=2):
        if "taker-volume" in url:
            return {"data": [[str((now - 3600) * 1000), "1", "3"]]}
        if "liquidation-orders" in url:
            return {"data": []}
        raise RuntimeError("down")
    orig, lq._get = lq._get, get
    try:
        with tempfile.TemporaryDirectory() as d:
            out = lq.collect(now, d)
    finally:
        lq._get = orig
    assert out["taker"]["buy_4h"] == 0.75 and out["liq"]["long_4h"] == 0
    assert out["multi"]["taker_4h"] == {"OKX": 0.75} and len(out["errors"]) == 3


if __name__ == "__main__":
    test_stable_cot_render()
    test_multi_exchange()
    test_collect_keeps_score_inputs()
    print("ok")
