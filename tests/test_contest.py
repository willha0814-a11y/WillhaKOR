"""대회 요약 계산 오프라인 테스트: python -m pytest -q tests/test_contest.py"""
import math
import random

from monitor import contest as ct

NOW = 1796830200  # 2026-12-09 15:30 UTC = 10:30 ET


def series(gran, n, price=50000, drift=0.0004, seed=3):
    random.seed(seed + gran)
    end = NOW - NOW % gran
    t0 = end - n * gran
    p, out = price, []
    for i in range(n + 1):
        o = p
        p = p * math.exp(drift + random.gauss(0, 0.004))
        out.append({"t": t0 + i * gran, "o": o, "h": max(o, p) * 1.001, "l": min(o, p) * 0.999,
                    "c": p, "v": 100 + random.random() * 50})
    return out


def test_build_and_render():
    d = ct.build(series(1800, 400), series(3600, 600), NOW, spot=49900)
    assert d["atr30"] > 0 and d["ema20"] and d["ema50"] and d["vwap"]
    assert d["trend"] in ("상승", "하락", "혼조", "엉킴")
    assert d["opening_range"] is not None          # 09:30 봉 완성됨(10:30 ET)
    md = ct.render(d)
    assert "대회 요약" in md and "셋업 후보" in md


def test_session_start_before_18():
    s = ct.session_start(NOW)                        # 10:30 ET → 전날 18:00 ET
    assert NOW - s == 16 * 3600 + 1800


def test_plan_long_short():
    p = ct.plan("롱", 50000, 49500)
    assert p["tp1"] == 50500 and p["tp2"] == 51000 and p["risk_per_contract"] == 50
    q = ct.plan("숏", 50000, 50400)
    assert q["tp2"] == 49200
    assert ct.plan("롱", 1, 1) is None
