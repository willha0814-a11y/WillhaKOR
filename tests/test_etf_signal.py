"""S4 ETF 신호 오프라인 테스트: python -m tests.test_etf_signal"""
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import calc
from monitor import etf_signal as es

ET = ZoneInfo("America/New_York")
CFG = {"enabled": True, "threshold": 300, "entry_hour": 11, "sl_atr": 1.5}


def t(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp())


def flows(date, total):
    return {"etf": {"last": {"date": date, "total": total}, "sum5": 0}}


def test_signal_window_once():
    assert es.signal(flows("2026-12-09", 177.1)["etf"], CFG) is None
    st = {}
    m, info = es.run(flows("2026-12-08", 418.2), st, t("2026-12-08 21:00"), 49000, 1500, CFG)
    assert len(m) == 1 and "→ 롱" in m[0] and "12/09 11:00 ET 이후" in m[0] and "46,750" in m[0], m
    assert "$" not in m[0]                                   # 금액 표시 없음(공개 저장소·텔레그램)
    assert info["valid_from"] == t("2026-12-09 11:00") and info["valid_to"] == t("2026-12-10 11:00")
    m2, _ = es.run(flows("2026-12-08", 418.2), st, t("2026-12-08 21:15"), 49000, 1500, CFG)
    assert m2 == []                                          # 같은 거래일 한 번만
    m3, _ = es.run(flows("2026-12-09", -535.7), st, t("2026-12-10 12:00"), 47000, 1400, CFG)
    assert len(m3) == 1 and "→ 숏" in m3[0] and "지금 시장가" in m3[0] and "49,100" in m3[0], m3
    m4, i4 = es.run(flows("2026-12-01", -900), {}, t("2026-12-03 12:00"), 47000, 1400, CFG)
    assert m4 == [] and i4["expired"]                        # 유효 시간 지나 확인 → 보내지 않음
    m5, _ = es.run(flows("2026-12-08", 418.2), {}, t("2026-12-08 21:00"), 49000, 1500, {**CFG, "enabled": False})
    assert m5 == []
    assert es.render(info)[0].startswith("- S4 ETF 신호")


def test_window_0830():
    """v15.1.0: 다음 날 08:30부터 그다음 날 11시까지."""
    cfg = {**CFG, "entry_hour": 8.5, "valid_hour": 11}
    st = {}
    m, info = es.run(flows("2026-12-08", 418.2), st, t("2026-12-08 21:00"), 49000, 1500, cfg)
    assert "12/09 08:30 ET 이후" in m[0], m
    assert info["valid_from"] == t("2026-12-09 08:30") and info["valid_to"] == t("2026-12-10 11:00")
    m2, _ = es.run(flows("2026-12-09", -400), {}, t("2026-12-10 09:00"), 47000, 1400, cfg)
    assert "지금 시장가" in m2[0] and "12/11 11:00" in m2[0], m2


def test_provisional():
    """IBIT 미집계(다른 날은 값 있음)면 잠정 표시, 신호 규칙은 그대로."""
    day = lambda d, i: {"date": d, "total": 400.0, "ibit": i}  # noqa: E731
    e = {"last": day("2026-12-28", None), "days": [day("2026-12-24", 135.7), day("2026-12-28", None)]}
    assert es.provisional(e)
    assert not es.provisional({"last": day("2026-12-28", 10.0), "days": e["days"][:1]})
    assert not es.provisional({"last": day("2026-12-28", None), "days": [day("2026-12-28", None)]})  # IBIT 열을 못 읽은 경우
    assert not es.provisional(None)
    m, _ = es.run({"etf": e}, {}, t("2026-12-28 20:00"), 49000, 800, CFG)
    assert len(m) == 1 and "잠정(IBIT 미집계)" in m[0]


def test_grade_s4():
    assert calc.RISK_BY_GRADE["S4"] == 1.0
    r, dd, notes = calc.applied_risk_pct("S4", 2867, 3229)
    assert r == 0.5 and notes                                 # 서킷 브레이커 −10% 절반
    e, sl = 47000, 47000 - 1.5 * 1450
    sz = calc.size(2867, 0.5, e, sl, 45, 0.1, 0.02)
    ev = calc.evaluate("롱", e, sl, None, None, 0.1, 0.02, None, None, 7)
    assert calc.checks("S4", "롱", e, sl, None, 1450, ev, sz) == []


if __name__ == "__main__":
    test_signal_window_once()
    test_window_0830()
    test_provisional()
    test_grade_s4()
    print("ok")
