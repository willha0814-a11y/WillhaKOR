"""S3·취침 점검 테스트: python -m tests.test_s3"""
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import plan as pl
from monitor import s3

ET = ZoneInfo("America/New_York")
SC = {"enabled": True, "lookback_bars": 120, "hours_et": [8, 22], "sl_min_pct": 2.0, "sl_max_pct": 6.0,
      "tp_r": 2.0, "risk_pct": 0.5, "cost_pct": 0.12, "valid_hours": 12, "max_per_day": 2}
CFG = {"s3": SC, "bedtime_hour_et": 22}


def bars(close_hour_et=14, breakout=True):
    end = int(datetime(2026, 12, 8, close_hour_et, 0, tzinfo=ET).timestamp())  # 마지막 봉 마감 시각
    out = []
    for k in range(200):
        t = end - (200 - k) * 3600
        c = 50000 + (k % 10) * 10
        out.append({"t": t, "o": c, "h": c + 50, "l": c - 50, "c": c})
    if breakout:
        out[-1].update({"h": 50600, "c": 50500})
    return out, end


def test_signal_and_messages():
    c1h, now = bars()
    sg = s3.signal(c1h, now + 60, 900, 45000, 44000, SC)
    assert sg and sg["side"] == "롱" and sg["level"] == 50140
    assert abs(sg["sl_pct"] - 2.0) < 1e-9 and sg["tp"] > sg["level"]
    assert abs(sg["margin_pct"] - 0.5 / 2.12 * 100 / 5) < 1e-9
    text, exp = s3.signal_msg(sg, now + 60, SC)
    assert text.startswith("🔵 S3 | 5일 돌파 리테스트 롱") and "자본의" in text and "$" not in text
    assert datetime.fromtimestamp(exp, ET).hour <= 23
    # 혼조(MA 사이)·시간 밖·돌파 없음 → 신호 없음
    assert s3.signal(c1h, now + 60, 900, 52000, 44000, SC) is None
    c2, n2 = bars(close_hour_et=2)
    assert s3.signal(c2, n2 + 60, 900, 45000, 44000, SC) is None
    c3, n3 = bars(breakout=False)
    assert s3.signal(c3, n3 + 60, 900, 45000, 44000, SC) is None


def test_run_pending_touch_cancel_block():
    c1h, now = bars()
    daily = {"ma50": 45000, "ma200": 44000}
    state = {}
    ctx = {"high_since_last": 50600, "low_since_last": 50400}
    msgs, info = s3.run(c1h, now + 60, 900, daily, ctx, state, CFG, {})
    assert len(msgs) == 1 and info["pending"]["level"] == 50140
    # 같은 봉 재실행 → 재발송 없음
    assert s3.run(c1h, now + 900, 900, daily, ctx, state, CFG, {})[0] == []
    # 리테스트 도달
    msgs, info = s3.run(c1h, now + 1800, 900, daily, {"high_since_last": 50300, "low_since_last": 50100}, state, CFG, {})
    assert "도달" in msgs[0] and info["pending"] is None
    # 차단 사유가 있으면 발송 안 함
    st2 = {}
    msgs, info = s3.run(c1h, now + 60, 900, daily, ctx, st2, CFG, {"s3_block": "스윙 보유 중"})
    assert msgs == [] and info["recent"][-1]["result"].startswith("차단")
    # 선행 이탈 취소
    st3 = {}
    s3.run(c1h, now + 60, 900, daily, ctx, st3, CFG, {})
    half = st3["s3"]["pending"]["half"]
    msgs, _ = s3.run(c1h, now + 900, 900, daily, {"high_since_last": half + 10, "low_since_last": 50400}, st3, CFG, {})
    assert "취소" in msgs[0]


def test_bedtime_and_meta():
    t22 = int(datetime(2026, 12, 8, 22, 5, tzinfo=ET).timestamp())
    st = {"s3": {"pending": {"side": "숏", "level": 46000}}}
    rules = [{"id": "s1", "kind": "진입 검토", "plan": {"scenario": "[재량] 돌파 롱", "entry": 47000}}]
    m = s3.bedtime(t22, st, CFG, rules, {"bedtime_note": "보유 롱 SL 45,200"}, 46500)
    assert m.startswith("🌙 취침 전 점검") and "S3 미체결" in m and "[재량] 돌파 롱" in m and "보유 롱 SL" in m
    assert s3.bedtime(t22 + 600, st, CFG, rules, {}, 46500) is None  # 하루 1회
    assert s3.bedtime(t22 - 3600, {}, CFG, rules, {}, 46500) is None  # 21시
    assert pl.validate_meta({"s3_block": "스윙 보유 중", "bedtime_note": "x"}) == []
    assert pl.validate_meta({"capital": 1})
    txt = pl.dump_alerts([], 0, {"s3_block": "스윙 보유 중"})
    assert 's3_block: "스윙 보유 중"' in txt




def test_plan_grade_s3():
    """grade 'S3': SL 2~6%·TP 2R 점검(S1의 2.5% 상한을 쓰지 않음)."""
    from monitor import calc
    e, sl = 40700, 42807                       # SL 5.18%
    tp = e - 2 * (sl - e)
    sz = calc.size(2881.94, 0.25, e, sl, 45, 0.1, 0.02)
    ev = calc.evaluate_single("숏", e, sl, tp, 0.1, 0.02, None, None, 2)
    assert calc.checks("S3", "숏", e, sl, tp, 2107, ev, sz) == []
    sl2 = 43500                                 # 6.9% → 건너뜀
    sz2 = calc.size(2881.94, 0.25, e, sl2, 45, 0.1, 0.02)
    ev2 = calc.evaluate_single("숏", e, sl2, e - 2 * (sl2 - e), 0.1, 0.02, None, None, 2)
    assert any("건너뜀" in b for b in calc.checks("S3", "숏", e, sl2, None, 2107, ev2, sz2))
    assert calc.RISK_BY_GRADE["S3"] == 0.5


if __name__ == "__main__":
    test_signal_and_messages()
    test_run_pending_touch_cancel_block()
    test_bedtime_and_meta()
    test_plan_grade_s3()
    print("ok")
