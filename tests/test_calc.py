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
    # 자본 2,000 · 위험 2% · 진입 50,000 · SL 48,500(3%) · 실효 3.121%
    s = calc.size(2000, 2.0, 50000, 48500, 45)
    close(s["eff_pct"], 3.121)
    assert s["qty"] == 0.0256                     # 40 / 0.0312 = 1,282$ → 0.02564 → 내림
    close(s["loss"], 0.0256 * 50000 * 0.03121)
    assert not s["capped"]
    # 증거금 상한: 위험 5%·SL 1% → 명목 8,929$ → 증거금 1,786$ > 30% 600$
    s = calc.size(2000, 5.0, 50000, 49500, 30)
    assert s["capped"] and s["margin"] <= 600 + 1e-6


def test_risk():
    assert calc.applied_risk_pct("정규", 2000, 2000)[0] == 1.0          # v14.0.0 정규 2% → 1%
    assert calc.applied_risk_pct("H3", 2000, 2000)[0] == 2.0          # v14.1.0 H3 0.5% → 2%
    assert calc.applied_risk_pct("H3-S", 2000, 2000)[0] == 2.0 and calc.applied_risk_pct("H3-S숏", 2000, 2000)[0] == 0.5
    assert calc.applied_risk_pct("H3", 2867, 3229)[0] == 1.0        # 서킷 브레이커 −10% 절반 유지
    assert calc.applied_risk_pct("H3", 2952, 3229)[0] == 2.0        # −8.6%, 걸린 적 없으면 전체
    assert calc.applied_risk_pct("H3", 2952, 3229, cb_active=True)[0] == 1.0   # 걸린 상태 −8.6% → 절반 유지
    assert calc.applied_risk_pct("S4", 3100, 3229, cb_active=True)[0] == 1.0   # −4.0% → 해제
    assert calc.applied_risk_pct("정규", 2000, 2000, confirmed_group=True)[0] == 5.0
    assert calc.applied_risk_pct("탐색", 1750, 2000)[0] == 0.5          # −12.5% → 절반
    assert calc.applied_risk_pct("정규", 1800, 2000, cooldown=True)[0] == 0.5  # −10% + 쿨다운 → 한 번만 절반
    assert calc.applied_risk_pct("정규", 1500, 2000)[0] == 0.0          # −25% → 중지
    assert calc.tier_risk_pct(12000) == 3.0


def test_ev():
    # 롱 50,000 · SL 49,000(2%) · TP1 51,500(3%) · TP2 54,000(8%)
    e = calc.evaluate("롱", 50000, 49000, 51500, 54000, fee_pct=0.02)
    close(e["p1"], 2 / 5)
    assert e["p2"] == 0.45                              # TP2/SL = 4배
    eff = 2.12
    close(e["rr"], 0.3 * 2.98 / eff + 0.7 * 7.98 / eff)
    r1, r2, rbe, rl = 2.98 / 2, 7.98 / 2, 0.98 / 2, eff / 2
    close(e["ev_R"], 0.4 * (0.3 * r1 + 0.7 * (0.45 * r2 + 0.55 * rbe)) - 0.6 * rl)
    # 숏은 대칭
    s = calc.evaluate("숏", 50000, 51000, 48500, 46000, fee_pct=0.02)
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
    assert any("SL 최소" in b for b in bad) and any("TP1 거리" in b for b in bad) and not any("손익비" in b for b in bad)   # v14.1.0 정규 손익비 단독 탈락 폐지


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
    assert r[0]["risk_pct"] == 1.0 and r[1]["risk_pct"] == 2.0 and r[1].get("rr") is None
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


def test_v14_h3_band_trend_trail():
    from monitor import alerts as al, main as mn
    # SL 거리 밴드: 7.5~12% → 3배, 12% 초과 → 건너뜀
    b = bars(130)
    b.append({"t": b[-1]["t"] + 14400, "o": b[-1]["c"], "h": 63000, "l": b[-1]["c"], "c": 62800, "v": 300, "done": True})
    s = calc.h3_state(b)[1][-1]
    assert s["leverage"] == (3 if s["sl_pct"] > 7.5 else 5) and s["skip"] == (s["sl_pct"] > 12)
    s3 = calc.h3_state(b, sl_mult=1.5)[1][-1]
    close(s3["sl"], 62800 - 1.5 * s3["atr"])                       # H3-S SL 1.5ATR
    # MA200 순방향만
    assert mn.h3_with_trend({"side": "롱", "close": 60000}, 55000) and not mn.h3_with_trend({"side": "롱", "close": 50000}, 55000)
    assert mn.h3_with_trend({"side": "숏", "close": 50000}, 55000) and not mn.h3_with_trend({"side": "숏", "close": 50000}, None)
    # 밤 신호·3배 문구
    hs = al.h3_signal_alert({"side": "숏", "close": 40000, "level": 40800, "sl": 42000, "chase_limit": 38500, "skip": False}, label="H3-S숏", days=7)
    assert hs.startswith("⚡ H3-S숏 신호 | 7일 이탈 숏")
    sz = calc.size(2867, 1.0, 40000, 42000, 45)
    assert calc.checks("H3-S숏", "숏", 40000, 42000, None, 1300, {"rr": None}, sz) == []
    h = al.h3_signal_alert({"side": "숏", "close": 40000, "level": 40800, "sl": 43400, "chase_limit": 38500, "skip": False, "leverage": 3}, night=True)
    assert "08:30" in h and "레버리지 3배" in h and "38,500 아래" in h
    # trail 상위 항목 검사·YAML 왕복
    tr = {"label": "H3", "side": "롱", "entry_time": "2026-12-01 11:00", "sl": 60000}
    assert pl.validate_meta({"trail": tr}) == [] and pl.validate_meta({"trail": {"side": "x", "sl": "a", "entry_time": "bad"}})
    import yaml
    doc = yaml.safe_load(pl.dump_alerts([], now_s=1, meta={"trail": tr}))
    assert doc["trail"]["sl"] == 60000 and doc["trail"]["side"] == "롱"
    # 트레일링 알림: 새 4H 마감에서 이익 쪽으로만, 같은 봉 중복 없음
    t_in = b[-1]["t"]
    for px in (64000, 66000):
        b.append({"t": b[-1]["t"] + 14400, "o": px, "h": px + 300, "l": px - 300, "c": px, "v": 100, "done": True})
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tr2 = {"label": "H3", "side": "롱", "entry_time": datetime.fromtimestamp(t_in, ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M"), "sl": 55000}
    st = {}
    m1 = mn.trail_check(tr2, b, b, st, 66000)
    assert m1 and "🔁 보유 관리" in m1 and st["trail"]["sl"] > 55000
    assert mn.trail_check(tr2, b, b, st, 66000) is None             # 같은 봉 두 번 알리지 않음
    b.append({"t": b[-1]["t"] + 14400, "o": 60000, "h": 60300, "l": 59700, "c": 60000, "v": 100, "done": True})
    before = st["trail"]["sl"]
    assert mn.trail_check(tr2, b, b, st, 60000) is None and st["trail"]["sl"] == before   # 하락해도 내리지 않음


if __name__ == "__main__":
    n = 0
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            n += 1
            print("ok", name)
    print(f"모두 통과 ({n}개)")
