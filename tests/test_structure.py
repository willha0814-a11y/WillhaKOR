"""구조 계산·검증 도구 오프라인 테스트."""
from monitor import structure as stc

H = 3600


def bar(t, o, h, l, c, v=100):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}


def zigzag(n=60, start=60000.0):
    """내려가는 지그재그: 고점·저점이 점점 낮아짐 (4H 봉)."""
    out, p = [], start
    for i in range(n):
        up = (i // 5) % 2 == 0
        o = p
        p = p + (600 if up else -1000)
        out.append(bar(i * 4 * H, o, max(o, p) + 200, min(o, p) - 200, p))
    return out


def test_trendline_resistance_descends_and_projects():
    bars = zigzag()
    t = stc.trendline(bars, "H", atr=1000.0, now_s=bars[-1]["t"] + 4 * H, run_ts=bars[-1]["t"] + 12 * H, lookback=60)
    assert t and t["kind"] == "저항"
    assert t["a"]["price"] > t["b"]["price"] and t["slope_per_4h"] < 0
    assert t["next_run"] < t["now"]  # 내려가는 선은 다음 실행 때 더 낮다
    assert t["status"].startswith(("유효", "돌파됨", "무효"))


def test_divergence_bullish():
    # 저점은 더 낮아지지만 두 번째 하락이 훨씬 약함 → RSI 저점은 높아짐
    closes = [100 - i * 2 for i in range(15)] + [72, 74, 76, 78, 80, 79, 77, 75, 73, 71.5, 72.5, 74, 76, 78, 80]
    bars = [bar(i * 4 * H, c, c + 0.5, c - 0.5, c) for i, c in enumerate(closes)]
    d = stc.divergence(bars, window=len(bars))
    assert any(x["type"] == "강세" for x in d["items"])


def test_trap_detection():
    bars = [bar(i * 4 * H, 100, 101, 99, 100) for i in range(10)]
    bars.append(bar(10 * 4 * H, 100, 106, 99.5, 104.5))  # 105 위로 꼬리, 종가 아래 복귀
    out = stc.traps(bars, [("레벨", 105.0)], atr=2.0)
    assert out and out[0]["type"].startswith("위 트랩")


def test_obstacle_score_range_and_grade():
    bars = zigzag(80)
    from monitor.calc import atr_series
    lv = {"price": round(bars[30]["h"]), "low": round(bars[30]["h"]) - 100, "high": round(bars[30]["h"]) + 100}
    x = stc.obstacle_score(bars, lv, 1000.0, atr_series(bars), 100, [], (None, None))
    assert 0 <= x["score"] <= 12 and set(x["pts"]) == {"반응", "크기", "두께", "TF", "거래량", "소진"}
    assert x["grade"] in ("강", "중", "약")


def test_verify_rows_order_and_sl_priority():
    b = [bar(i * H, 100, 100.5, 99.5, 100) for i in range(5)]
    b += [bar(5 * H, 100, 100, 98, 98.5)]          # 롱 진입가 99 도달
    b += [bar(6 * H, 98.5, 103, 98.4, 102.5)]      # TP1 102 도달
    b += [bar(7 * H, 102.5, 102.6, 96, 96.5)]      # SL 97 도달
    r = stc.verify_rows([{"id": 1, "side": "롱", "entry": 99, "sl": 97, "tp1": 102, "tp2": 108, "since": 0}], b, 2.0)[0]
    assert r["entry_t"] == 5 * H and list(r["events"]) == ["tp1", "sl"]
    assert r["Q"] == 2.0 and r["R"] == 1.5
    # 같은 봉에 SL·TP1 모두 닿으면 SL 우선
    b2 = b[:6] + [bar(6 * H, 98.5, 103, 96, 100)]
    r2 = stc.verify_rows([{"id": 2, "side": "롱", "entry": 99, "sl": 97, "tp1": 102, "since": 0}], b2, 2.0)[0]
    assert r2["first"] == "sl" and "tp1" not in r2["events"]


def test_verify_not_reached():
    b = [bar(i * H, 100, 101, 99.5, 100) for i in range(5)]
    r = stc.verify_rows([{"id": 3, "side": "롱", "entry": 98, "sl": 96, "since": 0}], b, 1.0)[0]
    assert r["status"] == "진입가 미도달" and r["closest_atr"] == 1.5


def test_verify_entry_without_closed_bar():
    """진입 시각 이후 마감된 1H 봉이 없으면 예외 없이 표시하고 다음 행을 계속 처리한다."""
    b = [bar(i * H, 100, 101, 99.5, 100) for i in range(5)]
    rows = [{"id": 1, "side": "롱", "entry": 100, "sl": 98, "since": 5 * H, "entry_t": 5 * H},
            {"id": 2, "side": "롱", "entry": 100, "sl": 98, "since": 0}]
    r = stc.verify_rows(rows, b, 1.0)
    assert r[0]["status"] == "진입 후 마감 봉 없음" and r[0]["Q"] is None
    assert r[1]["Q"] == 1.0


def test_next_run_ts_slots():
    from datetime import datetime
    t = int(datetime(2026, 12, 5, 21, 0, tzinfo=stc.ET).timestamp())
    assert stc.et(stc.next_run_ts(t)) == "12/06 08:30"


def test_divergence_tags_zone_double():
    # 세 번 연속 저점 갱신, 하락 폭은 점점 작아짐 → 더블 강세 다이버전스, RSI 극단(≤30)
    closes = [100 - i * 3 for i in range(12)]                       # 강한 하락 → RSI 매우 낮음
    closes += [70, 72, 74, 72, 69, 66.5, 68, 70, 72, 70, 67.5, 65.8, 67, 69, 71, 73]
    bars = [bar(i * 4 * H, c, c + 0.3, c - 0.3, c) for i, c in enumerate(closes)]
    d = stc.divergence(bars, window=len(bars))
    bull = [x for x in d["items"] if x["type"] == "강세"]
    assert bull and bull[0]["tf"] == "4H" and "zone" in bull[0] and "double" in bull[0]


def line_bars(n, hi0, hi_step, lo0, lo_step, vol0=200.0, vol_step=-6.0):
    """고점은 hi_step, 저점은 lo_step씩 움직이는 지그재그(4봉 주기)."""
    out = []
    for i in range(n):
        hi, lo = hi0 + hi_step * i, lo0 + lo_step * i
        top = i % 4 == 1
        bot = i % 4 == 3
        h = hi if top else hi - (hi - lo) * 0.4
        l = lo if bot else lo + (hi - lo) * 0.4
        c = (h + l) / 2
        out.append(bar(i * 4 * H, c, h, l, c, max(vol0 + vol_step * i, 10)))
    return out


def test_triangle_candidate():
    bars = line_bars(24, 52000, -60, 48000, 60)
    atr = 800.0
    now = bars[-1]["t"] + 4 * H
    tr4 = [stc.trendline(bars, "H", atr, now, now + 8 * H, 90), stc.trendline(bars, "L", atr, now, now + 8 * H, 90)]
    tr4 = [t for t in tr4 if t]
    price = bars[-1]["c"]
    t = stc.triangle(tr4, bars, atr, price)
    assert t and t["vol_down"] and t["entrance"] > 0
    assert t["target_up"] - t["trigger_up"] == t["entrance"] and t["trigger_dn"] - t["target_dn"] == t["entrance"]


def test_fib_down_wave():
    bars = [bar(i * 4 * H, 60000 - i * 100, 60100 - i * 100, 59900 - i * 100, 60000 - i * 100) for i in range(60)]
    bars += [bar((60 + i) * 4 * H, 54200, 54300, 54100, 54200) for i in range(5)]
    f = stc.fib_levels(bars, 500.0, [56300])
    assert f["wave"] == "하락" and f["confirmed"]
    l618 = next(x for x in f["levels"] if x["ratio"] == 0.618)
    assert abs(l618["price"] - (f["lo"] + (f["hi"] - f["lo"]) * 0.618)) <= 1
    assert any(x["confluence"] for x in f["levels"])


def test_obstacle_exhaustion_wick_pierce():
    """한 번 테스트 중 꼬리가 레벨을 0.3×ATR 넘게 관통하면 소진 0점(테스트 2회 이하여도)."""
    atr = 1000.0
    lv = {"price": 50000.0, "low": 50000.0, "high": 50000.0}
    bars = [bar(i * 4 * H, 52000, 52200, 51800, 52000) for i in range(5)]
    bars.append(bar(5 * 4 * H, 52000, 52000, 50000, 50500))      # 첫 테스트(위에서 접근)
    bars += [bar((6 + i) * 4 * H, 51500, 52500, 51200, 52000) for i in range(4)]
    bars.append(bar(10 * 4 * H, 52000, 52000, 49200, 50800))      # 두 번째 테스트, 꼬리 관통(−0.8 ATR)
    bars += [bar((11 + i) * 4 * H, 51500, 52500, 51200, 52000) for i in range(4)]
    x = stc.obstacle_score(bars, lv, atr, [atr] * len(bars), 100, [], (None, None))
    assert x["tests"] == 2 and x["pierced"] and x["pts"]["소진"] == 0
