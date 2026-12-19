"""가격 지도 그림(monitor/pricemap.py) 테스트."""
import tempfile
from pathlib import Path

from monitor import pricemap as pm

S = {"price": 46633, "atr4": 1000, "generated_et": "12/18 20:30", "range_24h": [43774, 46960],
     "levels_above": [{"price": 47000, "low": 46800, "high": 47118, "touches": 5}],
     "levels_below": [{"price": 46172, "low": 46044, "high": 46365, "touches": 6},
                      {"price": 45642, "low": 45617, "high": 45667, "touches": 2}],
     "options": {"puts": [{"strike": 45000}], "calls": [{"strike": 48000}]},
     "structure": {"obstacles_above": [{"price": 47010, "grade": "중", "score": 7}],
                   "obstacles_below": [{"price": 46172, "grade": "강", "score": 8}],
                   "trend_4h": [{"kind": "저항", "a": {"t": 0, "price": 48000}, "b": {"t": 14400, "price": 47900},
                                 "slope_per_4h": -100, "now": 45700, "status": "유효"}],
                   "fib": {"levels": [{"ratio": 0.382, "price": 48676}]}}}
B4 = [{"t": i * 14400, "o": 46000, "h": 46300, "l": 45800, "c": 46100} for i in range(40)]
B1 = [{"t": 40 * 14400 + h * 3600, "o": 46100, "h": 46500, "l": 46000, "c": 46400} for h in range(2)]


def test_build_values():
    d = pm.build(S, B4, B1, {"entry": 44165, "sl": 44164, "tp": 48100})
    assert len(d["bars"]) == 31 and d["bars"][-1]["c"] == 46633 and d["bars"][-1]["h"] == 46633
    up = d["bands"][0]
    assert up["grade"] == "중" and up["score"] == 7 and round(up["dist"], 2) == 0.37 and "라운드 47k" in up["tags"]
    dn = d["bands"][1]
    assert dn["grade"] == "강" and "현재가 포함" not in dn["tags"] and "라운드 46k" in dn["tags"]
    assert d["bands"][2]["grade"] is None and "4H 저항선" in d["bands"][2]["tags"]


def test_render_png():
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        return
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "m.png"
        pm.render(pm.build(S, B4, B1, {"entry": 44165, "sl": 44164, "tp": 48100}), out)
        assert out.stat().st_size > 10000
        out2 = Path(td) / "s.png"
        pm.render_simple(pm.build(S, B4, B1, {"entry": 44165, "sl": 44164, "tp": 48100}), out2)
        assert out2.stat().st_size > 10000


if __name__ == "__main__":
    test_build_values()
    test_render_png()
    print("ok")
