"""유동성·종합 방향 점수 오프라인 테스트: python -m tests.test_liquidity"""
import csv
import json
import shutil
import tempfile
from pathlib import Path

from monitor import liquidity as lq
from monitor import main as mn
from monitor import structure as stc
from tests import test_core as tc

NOW = tc.NOW


def bars4(prices, v=100):
    return [{"t": i * 14400, "o": p, "h": p + 50, "l": p - 50, "c": p, "v": v, "done": True} for i, p in enumerate(prices)]


def test_pure():
    bk = lq.book_depth([["100", "5"], ["99.6", "3"], ["98", "10"]], [["100.2", "2"], ["100.9", "1"], ["105", "9"]])
    assert bk["bid_05"] == 8.0 and bk["ask_05"] == 2.0 and bk["imb_05"] == 0.6, bk
    assert bk["bid_1"] == 8.0 and bk["ask_1"] == 3.0
    ev = lq.parse_okx_liq([{"details": [
        {"posSide": "long", "side": "sell", "sz": "100", "bkPx": "50000", "ts": str((NOW - 600) * 1000)},
        {"posSide": "short", "side": "buy", "sz": "10", "bkPx": "50000", "ts": str((NOW - 3 * 3600) * 1000)},
        {"posSide": "net", "side": "sell", "sz": "1", "bkPx": "50000", "ts": str((NOW - 9 * 3600) * 1000)},
        {"bad": 1}]}])
    assert len(ev) == 3 and ev[0]["usd"] == 50000.0 and ev[1]["side"] == "short" and ev[2]["side"] == "long"
    m = lq.merge_liq(ev[:1], ev, NOW)            # 중복 제거 + 5시간 밖(9시간 전) 삭제
    assert len(m) == 2, m
    s = lq.liq_sums(m, NOW)
    assert s == {"long_1h": 50000, "short_1h": 0, "long_4h": 50000, "short_4h": 5000}, s
    tk = lq.taker_ratio([[str((NOW - 3600) * 1000), "40", "60"], [str((NOW - 20 * 3600) * 1000), "100", "0"]], NOW)
    assert tk == {"buy_4h": 0.6, "buy_24h": 0.3}, tk
    assert lq.vol_multiple(bars4([1] * 30, 100)[:-1] + [dict(bars4([1])[0], v=200)]) == 2.0


def test_direction():
    down = bars4([80, 90, 100, 90, 80, 70, 80, 90, 80, 70, 60, 70, 80, 70, 60, 50, 55, 58])     # 고·저점 모두 낮아짐
    daily = {"ma50": 200, "ma200": 300}
    d = lq.direction(55, daily, down, stc.swings, "가격↓OI↑",
                     {"long_4h": 5e6, "short_4h": 1e6}, {"buy_4h": 0.44}, {"imb_1": -0.3})
    assert (d["trend"], d["structure"], d["flow"], d["total"], d["label"]) == (-1, -1, -1, -3, "하락 우위"), d
    d2 = lq.direction(55, daily, down, stc.swings, "가격↑OI↑", None, {"buy_4h": 0.50}, None)
    assert d2["flow"] == 0 and d2["total"] == -2      # 투표 +1은 수급 0
    assert lq.direction(250, daily, [], stc.swings)["total"] == 0
    assert any("종합 방향" in x for x in lq.render(None, d, 1.6))


def test_log_and_eval():
    tmp = Path(tempfile.mkdtemp())
    p = tmp / "direction_log.csv"
    d = {"trend": -1, "structure": -1, "flow": 0, "total": -2}
    assert lq.log_row(p, 14400, 100.0, d, 1.2, None, "가격↓OI↓", -0.003, 0.001)
    assert not lq.log_row(p, 14400, 100.0, d, 1.2, None, None, None, None)   # 같은 봉 중복 안 씀
    lq.log_row(p, 28800, 100.0, dict(d, total=1), 1.0, None, None, None, None)
    rows = list(csv.DictReader(p.open(encoding="utf-8")))
    assert len(rows) == 2
    bars = [{"t": 14400 + i * 3600 - 3600, "c": 100 - i} for i in range(1, 100)]
    res = lq.evaluate(rows, bars)
    r = next(x for x in res if x["total"] == -2 and x["h"] == 4)
    assert r["n"] == 1 and r["mean_pct"] < 0 and r["hit"] == 1.0, res
    r = next(x for x in res if x["total"] == 1 and x["h"] == 4)
    assert r["hit"] == 0.0


class FakeLiq(tc.Fake):
    def liquidity(self, now, data_dir):
        return {"ts": now, "errors": [], "book": {"mid": 1, "bid_05": 10, "ask_05": 20, "imb_05": -0.33,
                                                   "bid_1": 30, "ask_1": 60, "imb_1": -0.33},
                "liq": {"long_1h": 2e6, "short_1h": 0, "long_4h": 6e6, "short_4h": 1e6},
                "taker": {"buy_4h": 0.45, "buy_24h": 0.48}}


def test_main_integration():
    tmp = Path(tempfile.mkdtemp())
    shutil.copy(mn.ROOT / "config.yaml", tmp / "config.yaml")
    shutil.copy(Path(__file__).resolve().parent / "fixtures" / "alerts_test.yaml", tmp / "alerts.yaml")
    old = (mn.ROOT, mn.DATA, mn.OUT)
    mn.ROOT, mn.DATA, mn.OUT = tmp, tmp / "data", tmp / "output"
    try:
        s1, _ = mn.run(NOW, FakeLiq(last_price=42400), lambda m: None)
        assert s1["direction"] and s1["direction"]["flow"] == -1, s1["direction"]
        md = (tmp / "output" / "summary.md").read_text(encoding="utf-8")
        assert "종합 방향(검증 전 참고)" in md and "청산(OKX BTC-USDT)" in md and "4H 거래량" in md
        log = (tmp / "data" / "direction_log.csv").read_text(encoding="utf-8").splitlines()
        assert len(log) == 2
        mn.run(NOW + 900, FakeLiq(last_price=42400), lambda m: None)   # 같은 4H 봉 → 추가 기록 없음
        assert len((tmp / "data" / "direction_log.csv").read_text(encoding="utf-8").splitlines()) == 2
        s3, _ = mn.run(NOW + 1800, tc.Fake(last_price=42400), lambda m: None)  # liquidity 없는 수집기도 동작
        assert s3["liquidity"] is None and s3["direction"] is not None
        json.dumps(s3, default=str)
    finally:
        mn.ROOT, mn.DATA, mn.OUT = old


if __name__ == "__main__":
    test_pure()
    test_direction()
    test_log_and_eval()
    test_main_integration()
    print("ok")
