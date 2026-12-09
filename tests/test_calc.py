"""계산 모듈 테스트: python -m tests.test_calc (인터넷 불필요)"""
import json
import math
import tempfile
from pathlib import Path

from monitor import calc
from monitor import plan as pl
from monitor import alerts as al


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


def test_h3_leverage():
    # v13.5: H3 SL 7.5~12%는 3배 격리(청산가 ×1.283), 12% 초과만 건너뜀
    ev = {"rr": None}
    sz5 = calc.size(2881.94, 0.25, 40811, 44779, 45)
    assert any("3배 필요" in b for b in calc.checks("H3", "숏", 40811, 44779, None, 1984, ev, sz5))
    sz3 = calc.size(2881.94, 0.25, 40811, 44779, 45, leverage=3)
    assert calc.checks("H3", "숏", 40811, 44779, None, 1984, ev, sz3) == []
    assert abs(sz3["margin"] - sz3["notional"] / 3) < 1e-9
    assert abs(calc.liq_price(40811, "숏", 3) - 40811 * 1.283) < 1
    assert abs(calc.liq_price(40000, "롱") - 34000) < 1e-6
    sz_far = calc.size(2881.94, 0.25, 40000, 45200, 45, leverage=3)
    assert any("건너뜀" in b for b in calc.checks("H3", "숏", 40000, 45200, None, 1984, ev, sz_far))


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
    assert pl.validate_alerts([{"id": "a", "type": "price_above", "level": 1, "kind": "몰라"}])
    assert yaml.safe_load(pl.dump_alerts(items, 1796500000))["generated_ts"] == 1796500000


def test_stale_alert():
    from monitor import alerts as al
    cfg = {"alert_cooldown_hours": 4, "dvol_spike_pct": 20, "fast_move_pct": 5, "analysis_stale_hours": 13.5}
    now = 1796500000
    st = {}
    m = al.system_alerts({"alerts_generated_ts": now - 14 * 3600}, st, now, cfg)
    assert any("분석 누락" in x for x in m), m
    assert not al.system_alerts({"alerts_generated_ts": now - 14 * 3600}, st, now + 600, cfg)  # 쿨다운
    assert not al.system_alerts({"alerts_generated_ts": now - 3600}, {}, now, cfg)
    assert not al.system_alerts({}, {}, now, cfg)  # 옛 alerts.yaml(시각 없음)은 검사 안 함


def test_telegram_format():
    from monitor import alerts as al
    ctx = {"price": 42900, "last_closed_4h": None}
    r = {"id": "explore-long-42400", "type": "price_below", "level": 42400, "kind": "진입 검토",
         "situation": "지지 구간 42,000~43,400 리테스트 도달", "action": "지정가 체결 확인 → 체결됐으면 TP·SL 바로 설정",
         "plan": {"scenario": "탐색 롱", "side": "롱", "order": "Buy 지정가 42,400", "entry": 42400, "sl": 41200,
                  "tp1": 44000, "tp2": 46500, "margin": 256, "qty": 0.03, "rr": 2.4}}
    m = al.format_alert(r, ctx)
    assert m.splitlines()[0] == "🟢 진입 검토 | 탐색 롱"
    assert "주문: 진입 42,400 · SL 41,200 · TP1 44,000(30%) · TP2 46,500(70%)" in m
    assert "사이즈: 증거금 $256 / 5배" in m and "펀딩" not in m and "수량" not in m
    # 옛 형식(note만)도 동작: 상황은 레벨 문구, 할 일은 note
    old = al.format_alert({"id": "trapfail-41700", "type": "close_4h_below", "level": 41700, "note": "롱 무효"}, ctx)
    assert old.startswith("🟡 재평가 | trapfail-41700") and "41,700" in old and "할 일: 롱 무효" in old
    # 방향 표시: plan 없는 재평가도 상위 side가 있으면 제목에 방향
    sd = al.format_alert({"id": "lose-44900", "type": "close_4h_below", "level": 44900, "kind": "재평가", "side": "숏",
                          "situation": "4H 종가 44,900 아래", "action": "리테스트 숏 재평가"}, ctx)
    assert sd.splitlines()[0] == "🟡 재평가 | 숏 · lose-44900"
    from monitor import plan as pl
    assert pl.validate_alerts([{"id": "a-1", "type": "price_above", "level": 1, "side": "롱"}]) == []
    assert pl.validate_alerts([{"id": "a-1", "type": "price_above", "level": 1, "side": "long"}])
    assert "    side: \"숏\"" in pl.dump_alerts([{"id": "a-1", "type": "price_above", "level": 1, "side": "숏"}], now_s=1)
    h = al.h3_signal_alert({"side": "롱", "close": 66100, "level": 65627, "sl": 61130, "chase_limit": 68600, "skip": False})
    assert "⚡ H3 신호" in h and "SL 61,130" in h and "68,600 위" in h


def test_h3_leverage_v135():
    close(calc.liq_pct(5), 15.0); close(calc.liq_pct(3), 28.3)
    close(calc.liq_price(40000, "숏", 3), 40000 * 1.283)
    assert calc.h3_leverage(7.0) == 5 and calc.h3_leverage(10.0) == 3 and calc.h3_leverage(12.5) is None
    # SL 11.8% 숏(12/4 사례): 5배면 레버리지 3배 필요 + 청산가 거리 미달, 3배면 통과
    sz5 = calc.size(2882, 0.25, 40811, 45639, 45)
    assert any("레버리지 3배 필요" in b for b in calc.checks("H3", "숏", 40811, 45639, None, 2414, {}, sz5))
    sz3 = calc.size(2882, 0.25, 40811, 45639, 45, leverage=3)
    assert calc.checks("H3", "숏", 40811, 45639, None, 2414, {}, sz3) == []
    close(sz3["margin"], sz3["notional"] / 3)
    close(sz3["loss"], sz5["loss"])                      # 1회 위험(손실)은 레버리지와 무관
    # 12% 초과는 건너뜀
    sz = calc.size(2882, 0.25, 40000, 45200, 45, leverage=3)
    assert any("건너뜀" in b for b in calc.checks("H3", "숏", 40000, 45200, None, 2600, {}, sz))
    # plan: H3는 SL 거리로 레버리지 자동 선택, 직접 지정도 가능
    out = pl.run_plan({"capital": 2882, "peak": 2882, "scenarios": [
        {"name": "H3 숏", "grade": "H3", "side": "숏", "entry": 40811, "sl": 45639},
        {"name": "H3 롱", "grade": "H3", "side": "롱", "entry": 65627, "sl": 60799},
        {"name": "규칙 외 역추세", "grade": "규칙 외 역추세", "side": "롱", "entry": 42800, "sl": 39600}]},
        {"atr4": 2414, "funding_8h_pct": -0.04, "basis_usd": 0, "price": 44000})
    a, b, c = out["scenarios"]
    assert a["leverage"] == 3 and a["fail"] == [] and a["liq"] > 52000
    assert b["leverage"] == 5 and b["fail"] == []
    assert c["risk_pct"] == 0.5
    assert "레버리지" in pl.fmt_plan(out)


def test_h3_ma200_and_alert_v135():
    b = bars(130)
    b.append({"t": b[-1]["t"] + 14400, "o": b[-1]["c"], "h": 63000, "l": b[-1]["c"], "c": 62800, "v": 300, "done": True})
    _, sig = calc.h3_state(b, ma200=70000)
    assert sig[-1]["ma200_ok"] is False and sig[-1]["lev"] == 5
    _, sig2 = calc.h3_state(b, ma200=50000)
    assert sig2[-1]["ma200_ok"] is True
    _, sig3 = calc.h3_state(b)
    assert sig3[-1]["ma200_ok"] is None
    h = al.h3_signal_alert({**sig[-1], "chase_limit": 64000})
    assert "MA200 역방향" in h and "주문" not in h
    h3 = al.h3_signal_alert({"side": "숏", "close": 40811, "level": 41000, "sl": 45639, "chase_limit": 38400,
                             "skip": False, "lev": 3, "ma200_ok": True})
    assert "레버리지 3배" in h3
    hs = al.h3_signal_alert({"side": "숏", "close": 40000, "level": 41000, "sl": 45200, "chase_limit": 38000, "skip": True})
    assert "12% 초과" in hs


if __name__ == "__main__":
    n = 0
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            n += 1
            print("ok", name)
    print(f"모두 통과 ({n}개)")
