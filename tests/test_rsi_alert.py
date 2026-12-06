"""15분 RSI 극단 + 핵심 레벨 알림 테스트."""
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import alerts as al

ET = ZoneInfo("America/New_York")
CFG = {"alert_cooldown_hours": 4, "dvol_spike_pct": 20, "fast_move_pct": 5, "analysis_stale_hours": 13.5,
       "rsi_alert": True, "rsi_alert_low": 30, "rsi_alert_high": 70, "quiet_hours_et": [23, 7]}


def ts(h):
    return int(datetime(2026, 12, 7, h, 10, tzinfo=ET).timestamp())


def ctx(r15, near=True):
    c = {"price": 41800.0, "rsi15": r15, "rsi1h": 35.0}
    if near:
        c["near_level"] = {"price": 41679, "dist_atr": -0.05, "touches": 2}
    return c


def test_fires_at_level_and_cooldown():
    st = {}
    m = al.system_alerts(ctx(24), st, ts(10), CFG)
    assert len(m) == 1 and "RSI 극단" in m[0] and "41,679" in m[0]
    assert al.system_alerts(ctx(22), st, ts(11), CFG) == []          # 4시간 쿨다운


def test_no_fire_without_level_or_mid_rsi():
    assert al.system_alerts(ctx(24, near=False), {}, ts(10), CFG) == []
    assert al.system_alerts(ctx(50), {}, ts(10), CFG) == []


def test_quiet_hours():
    assert al.system_alerts(ctx(24), {}, ts(2), CFG) == []            # 02:10 ET 수면 시간
    assert al.system_alerts(ctx(24), {}, ts(23), CFG) == []
    assert len(al.system_alerts(ctx(80), {}, ts(7), CFG)) == 1        # 07:10은 허용
