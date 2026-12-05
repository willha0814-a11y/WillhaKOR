"""계산 모듈 테스트: python -m tests.test_calc (인터넷 불필요)"""
import json
import math
import tempfile
from pathlib import Path

from monitor import calc
from monitor import plan as pl


def close(a, b, tol=1e-6):
    assert abs(a - b) <= tol, (a, b)


def test_size():
    # 자본 2,000 · 위험 2% · 진입 50,000 · SL 48,500(3%) · 실효 3.12%
    s = calc.size(2000, 2.0, 50000, 48500, 45)
    close(s["eff_pct"], 3.12)
    assert s["qty"] == 0.0256                     # 40 / 0.0312 = 1,282$ → 0.02564 → 내림
    close(s["loss"], 0.0256 * 50000 * 0.0312)
    assert not s["capped"]
    # 증거금 상한: 위험 5%·SL 1% → 명목 8,929$ → 증거금 1,786$ > 30% 600$
    s = calc.size(2000, 5.0, 50000, 49500, 30)
    assert s["capped"] and s["margin"] <= 600 + 1e-6


def test_risk():
    assert calc.applied_risk_pct("정규", 2000, 2000)[0] == 2.0
    assert calc.applied_risk_pct("H3", 2000, 2000)[0] == 0.5
    assert calc.applied_risk_pct("정규", 2000, 2000, confirmed_group=True)[0] == 5.0
    assert calc.applied_risk_pct("탐색", 1750, 2000)[0] == 0.5          # −12.5% → 절반
    assert calc.applied_risk_pct("정규", 1800, 2000, cooldown=True)[0] == 1.0  # −10% + 쿨다운 → 한 번만 절반
    assert calc.applied_risk_pct("정규", 1500, 2000)[0] == 0.0          # −25% → 중지
    assert calc.tier_risk_pct(12000) == 3.0


def test_ev():
    # 롱 50,000 · SL 49,000(2%) · TP1 51,500(3%) · TP2 54,000(8%)
    e = calc.evaluate("롱", 50000, 49000, 51500, 54000)
    close(e["p1"], 2 / 5)
    assert e["p2"] == 0.45                              # TP2/SL = 4배
    eff = 2.12
    close(e["rr"], 0.3 * 2.98 / eff + 0.7 * 7.98 / eff)
    r1, r2, rbe, rl = 2.98 / 2, 7.98 / 2, 0.98 / 2, eff / 2
    close(e["ev_R"], 0.4 * (0.3 * r1 + 0.7 * (0.45 * r2 + 0.55 * rbe)) - 0.6 * rl)
    # 숏은 대칭
    s = calc.evaluate("숏", 50000, 51000, 48500, 46000)
    close(s["ev_R"], e["ev_R"])
    # 펀딩: 롱이 플러스 펀딩이면 비용, 숏은 받는 쪽이라 0
    f = calc.evaluate("롱", 50000, 49000, 51500, 54000, funding_8h_pct=0.01, hold_days=3)
    close(f["funding_cost_pct"], (0.5 * 0.01 + 0.5 * 0.002) * 9)
    assert calc.evaluate("숏", 50000, 51000, 48500, 46000, funding_8h_pct=0.01)["funding_cost_pct"] == 0
    try:
        calc.evaluate("롱", 50000, 51000, 52000, 53000)
        raise AssertionError("SL 방향 오류를 못 잡음")
    except ValueError:
        pass


def test_checks():
    sz = calc.size(2000, 2, 50000, 49800, 45)
    ev = calc.evaluate("롱", 50000, 49800, 50500, 50600)
    bad = calc.checks("정규", "롱", 50000, 49800, 50500, 1000, ev, sz)
    assert any("SL 최소" in b for b in bad) and any("TP1 거리" in b for b in bad) and any("손익비" in b for b in bad)


def bars(n, start=60000, step=0.0, t0=1_700_000_000):
    out, p = [], start
    for i in range(n):
        o = p
        p = p * (1 + step) + (150 if i % 2 else -150)
        out.append({"t": t0 + i * 14400, "o": o, "h": max(o, p) + 200, "l": min(o, p) - 200, "c": p, "v": 100, "done": True})
    return out


def test_h3():
    b = bars(130)
    cur, sig = calc.h3_state(b)
    assert cur and not sig                               # 횡보 → 신호 없음
    b.append({"t": b[-1]["t"] + 14400, "o": b[-1]["c"], "h": 63000, "l": b[-1]["c"], "c": 62800, "v": 300, "done": True})
    cur, sig = calc.h3_state(b)
    assert sig and sig[-1]["side"] == "롱" and sig[-1]["t"] == b[-1]["t"]
    s = sig[-1]
    close(s["sl"], 62800 - 2 * s["atr"])
    # 트레일링: 이후 상승하면 올라가고, 하락해도 내려가지 않음
    t_in = b[-1]["t"]
    for px in (63500, 64500, 63000):
        b.append({"t": b[-1]["t"] + 14400, "o": px, "h": px + 300, "l": px - 300, "c": px, "v": 100, "done": True})
    tr = calc.h3_trail(b, t_in, "롱", prev_sl=s["sl"])
    assert tr["extreme_close"] == 64500 and tr["sl"] >= s["sl"]
    tr2 = calc.h3_trail(b, t_in, "롱", prev_sl=tr["sl"] + 5000)
    assert tr2["sl"] == tr["sl"] + 5000                   # 불리한 쪽 이동 금지


def test_plan_and_alerts():
    out = pl.run_plan({"capital": 2000, "scenarios": [
        {"name": "정규 롱", "grade": "정규", "side": "롱", "entry": 50000, "sl": 48500, "tp1": 52500, "tp2": 56000},
        {"name": "H3 숏", "grade": "H3", "side": "숏", "entry": 50000, "sl": 54000}]},
        {"atr4": 1000, "funding_8h_pct": 0.001, "basis_usd": -200, "price": 50000})
    r = out["scenarios"]
    assert r[0]["risk_pct"] == 2.0 and r[1]["risk_pct"] == 0.5 and r[1].get("rr") is None
    assert r[0]["app"]["entry"] == 49800                 # |−0.4%| ≥ 0.3% → 보정
    assert "| 항목 |" in pl.fmt_plan(out)
    items = [{"id": "h3-long-62000", "type": "close_4h_above", "level": 62000, "note": "H3 \"돌파\" 롱: 4H 종가 확인",
              "plan": {"scenario": "[H3] 20일 돌파 롱", "side": "롱", "entry": 62000}},
             {"id": "sl-near-48900", "type": "price_below", "level": 48900.5, "once": False}]
    assert not pl.validate_alerts(items)
    text = pl.dump_alerts(items)
    import yaml
    back = yaml.safe_load(text)["alerts"]
    assert back[0]["note"] == items[0]["note"] and back[1]["level"] == 48900.5 and back[1]["once"] is False
    assert pl.validate_alerts([{"id": "a b", "type": "x", "level": "1"}])


if __name__ == "__main__":
    n = 0
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            n += 1
            print("ok", name)
    print(f"모두 통과 ({n}개)")
