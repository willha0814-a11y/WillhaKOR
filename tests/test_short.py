"""단기(S1) 등급·알림 테스트: python -m tests.test_short"""
from monitor import alerts as al
from monitor import calc
from monitor import plan as pl


def test_short_grade():
    r, _, _ = calc.applied_risk_pct("단기", 2000, 2000)
    assert r == 0.5
    r, _, notes = calc.applied_risk_pct("단기", 1700, 2000)  # −15% → 절반
    assert r == 0.25 and notes
    ev = calc.evaluate_single("롱", 46000, 45540, 46920)   # SL 1.0%, TP 2.0%
    assert abs(ev["sl_pct"] - 1.0) < 1e-9 and ev["p1"] < 0.34 and ev["rr"] > 1.5
    sz = calc.size(2000, 0.5, 46000, 45540, 45)
    assert calc.checks("단기", "롱", 46000, 45540, 46920, 2000, ev, sz) == []
    ev2 = calc.evaluate_single("롱", 46000, 45770, 46400)  # SL 0.5% → 미달
    sz2 = calc.size(2000, 0.5, 46000, 45770, 45)
    bad = calc.checks("단기", "롱", 46000, 45770, 46400, 2000, ev2, sz2)
    assert any("1.0%" in b for b in bad)


def test_short_plan_and_alert():
    out = pl.run_plan({"capital": 2000, "scenarios": [
        {"name": "S1-A", "grade": "단기", "side": "숏", "entry": 46500, "sl": 47000, "tp1": 45500, "tp2": 44000}]},
        {"atr4": 2100, "price": 46100, "funding_8h_pct": 0.0})
    sc = out["scenarios"][0]
    assert sc["risk_pct"] == 0.5 and sc["tp2"] is None and sc["fail"] == []
    items = [{"id": "s1a-short-46500", "type": "price_above", "level": 46500, "kind": "단기", "announce": True,
              "situation": "1H 저항 46.5k 되돌림", "action": "앱에 지정가·SL·TP 동시 설정",
              "plan": {"scenario": "[단기] S1-A 숏", "side": "숏", "entry": 46500, "sl": 47000, "tp1": 45500,
                       "margin": 380, "invalid": "다음 분석(16:30)까지 미체결이면 취소", "chase": "45,900 아래면 진입 금지"}}]
    assert pl.validate_alerts(items) == []
    assert pl.validate_alerts([{**items[0], "kind": "진입 검토"}])  # announce는 단기만
    state = {}
    msgs = al.short_announcements(items, state, 0)
    assert len(msgs) == 1 and msgs[0].startswith("🔵 단기 | 새 주문안") and "TP1 45,500(전량)" in msgs[0]
    assert al.short_announcements(items, state, 0) == []  # 같은 id 재발송 없음
    txt = pl.dump_alerts(items, 0)
    assert "announce: true" in txt and 'kind: "단기"' in txt


if __name__ == "__main__":
    test_short_grade()
    test_short_plan_and_alert()
    print("ok")
