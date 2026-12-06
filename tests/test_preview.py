"""예고 알림·예고 종료·밤사이 요약 테스트 (인터넷 없이)."""
from datetime import datetime, timezone

from monitor import preview as pv

CFG = {"quiet_hours_et": [23, 7],
       "preview": {"enabled": True, "buffer_atr": 0.2, "max_per_day": 6, "night_summary_hour": 7}}
ATR = 1000


def ts(y, mo, d, h, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp())


def bar30(t, c):
    return {"t": t, "o": c, "h": c, "l": c, "c": c, "v": 1, "done": True}


def bar4(t, c):
    return {"t": t, "o": c, "h": c, "l": c, "c": c, "v": 1, "done": True}


ENTRY = {"id": "bo-43400", "type": "close_4h_above", "level": 43400, "kind": "진입 검토",
         "plan": {"scenario": "돌파 리테스트 롱", "entry": 43400, "sl": 42300}}
EXPLORE = {"id": "ex-43400", "type": "close_4h_above", "level": 43400, "kind": "진입 검토",
           "plan": {"scenario": "[탐색] 돌파 롱"}}
REEVAL = {"id": "re-43400", "type": "close_4h_above", "level": 43400, "kind": "재평가"}
HOLD = {"id": "inv-41700", "type": "close_4h_below", "level": 41700, "kind": "보유 정리",
        "plan": {"sl": 41200}}


def test_preview_then_fail_daytime():
    st = {"last_30m_t_seen": ts(2026, 12, 5, 13, 30)}
    t30 = ts(2026, 12, 5, 14, 0)            # 14:00~14:30 UTC (09:00~09:30 ET)
    now = t30 + 1800 + 60
    done4 = [bar4(ts(2026, 12, 5, 8), 43000)]
    out = pv.run([ENTRY, EXPLORE, REEVAL], [bar30(t30, 43700)], done4, ATR, st, now, CFG, set())
    assert len(out) == 1, out
    text, silent = out[0]
    assert silent and text.startswith("⏳ 예고 | 돌파 리테스트 롱")
    assert "11:00 ET 4H 마감" in text and "진입 금지" in text
    # 같은 레벨 다시 넘겨도 예고 1회
    out = pv.run([ENTRY], [bar30(t30 + 1800, 43800)], done4, ATR, st, now + 1800, CFG, set())
    assert out == []
    # 4H 마감 43,150 → 예고 종료
    done4.append(bar4(ts(2026, 12, 5, 12), 43150))
    out = pv.run([ENTRY], [], done4, ATR, st, ts(2026, 12, 5, 16, 15), CFG, set())
    assert len(out) == 1 and out[0][0].startswith("✖ 예고 종료 | 43,400 돌파 실패"), out
    assert "4H 종가 43,150" in out[0][0]


def test_preview_then_confirmed_no_extra():
    st = {"last_30m_t_seen": ts(2026, 12, 5, 13, 30)}
    t30 = ts(2026, 12, 5, 14, 0)
    done4 = [bar4(ts(2026, 12, 5, 8), 43000)]
    assert pv.run([ENTRY], [bar30(t30, 43700)], done4, ATR, st, t30 + 1860, CFG, set())
    done4.append(bar4(ts(2026, 12, 5, 12), 43650))
    out = pv.run([ENTRY], [], done4, ATR, st, ts(2026, 12, 5, 16, 15), CFG, {"bo-43400"})
    assert out == []  # 확정 알림이 따로 나감


def test_buffer_and_4h_boundary():
    st = {"last_30m_t_seen": ts(2026, 12, 5, 13, 30)}
    t30 = ts(2026, 12, 5, 14, 0)
    assert pv.run([ENTRY], [bar30(t30, 43550)], [], ATR, st, t30 + 1860, CFG, set()) == []  # 버퍼(200) 미달
    st = {"last_30m_t_seen": ts(2026, 12, 5, 15, 0)}
    t30 = ts(2026, 12, 5, 15, 30)           # 16:00 UTC 마감 = 4H 마감과 같음
    assert pv.run([ENTRY], [bar30(t30, 44000)], [], ATR, st, t30 + 1860, CFG, set()) == []


def test_quiet_hours_and_night_summary():
    st = {"last_30m_t_seen": ts(2026, 12, 6, 5, 0)}
    t30 = ts(2026, 12, 6, 5, 30)            # 00:30 ET (수면)
    rules = [ENTRY, HOLD]
    b = [bar30(t30, 43700)]
    out = pv.run(rules, b, [], ATR, st, t30 + 1860, CFG, set())
    assert out == [] and st["night"]["previews"] == 1
    # 보유 정리 예고는 수면 시간에도 소리 있게
    st["last_30m_t_seen"] = t30
    out = pv.run(rules, [bar30(t30 + 1800, 41400)], [], ATR, st, t30 + 3660, CFG, set())
    assert len(out) == 1 and out[0][1] is False and "위험" in out[0][0] and "SL 41,200" in out[0][0]
    pv.note_confirmed(st, t30 + 3700, CFG, ["돌파 리테스트 롱"])
    c1h = [{"t": ts(2026, 12, 6, 5), "o": 1, "h": 44000, "l": 41000, "c": 1, "v": 1}]
    assert pv.night_summary(st, ts(2026, 12, 6, 11, 50), CFG, c1h, 43000, rules) is None  # 06:50 ET
    ns = pv.night_summary(st, ts(2026, 12, 6, 12, 5), CFG, c1h, 43000, rules)            # 07:05 ET
    assert ns.startswith("🌙 밤사이 요약 (23:00~07:00 ET)"), ns
    assert "현재: 43,000 · 밤사이 범위 41,000~44,000" in ns
    assert "예고 1건 · 확정 1건(돌파 리테스트 롱) · 실패 0건" in ns and "보유: 있음" in ns
    assert pv.night_summary(st, ts(2026, 12, 6, 12, 20), CFG, c1h, 43000, rules) is None  # 하루 1회
    assert pv.night_summary({}, ts(2026, 12, 6, 16, 0), CFG, c1h, 43000, rules) is None  # 11:00 ET 이후는 안 보냄


def test_daily_cap():
    cfg = {**CFG, "preview": {**CFG["preview"], "max_per_day": 1}}
    st = {"last_30m_t_seen": ts(2026, 12, 5, 13, 30)}
    r2 = {**ENTRY, "id": "bo-43500", "level": 43500}
    out = pv.run([ENTRY, r2], [bar30(ts(2026, 12, 5, 14), 44000)], [], ATR, st, ts(2026, 12, 5, 14, 31), cfg, set())
    assert len(out) == 1
