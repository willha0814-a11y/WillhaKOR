"""판단 전환(combo) 알림·자동 만료(expires) 테스트."""
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import alerts as al
from monitor import plan as pl

ET = ZoneInfo("America/New_York")


def ts(d, h, m=5):
    return int(datetime(2026, 12, d, h, m, tzinfo=ET).timestamp())


UP = {"id": "flip-up-47000", "type": "combo", "level": 47000, "kind": "판단 전환", "side": "롱",
      "situation": "47.0k 4H 종가 돌파 + 합산 OI 4h +1% 이상", "action": "다음 분석 확인",
      "conds": [{"m": "close_4h", "op": "above", "v": 47000}, {"m": "oi_agg_4h", "op": "above", "v": 1.0}],
      "expires": "2026-12-21 08:30"}
DN = {"id": "flip-dn", "type": "combo", "level": 46000, "kind": "판단 전환",
      "conds": [{"m": "cb_prem", "op": "below", "v": -0.05}, {"m": "cb_prem_raw", "op": "below", "v": 0},
                {"m": "oi_agg_4h", "op": "below", "v": -0.3}]}


def ctx(c4, oi4, prem=0.1, raw=0.05):
    return {"price": c4, "high_since_last": c4, "low_since_last": c4, "last_closed_4h": {"t": ts(19, 3, 0), "c": c4},
            "oi_agg_4h": oi4, "cb_prem": prem, "cb_prem_raw": raw}


def test_up_needs_both_and_new_4h():
    st = {"last_4h_t_seen": 0}
    assert al.evaluate([UP], ctx(47100, 0.5), st, ts(19, 7), 4) == []          # OI 부족
    st = {"last_4h_t_seen": 0}
    out = al.evaluate([UP], ctx(47100, 1.2), st, ts(19, 7), 4)
    assert len(out) == 1 and "판단 전환" in out[0] and "합산 OI 4h +1.20%" in out[0]
    st = {"last_4h_t_seen": ts(19, 3, 0)}                                       # 새 4H 마감 아님
    assert al.evaluate([UP], ctx(47100, 1.2), st, ts(19, 7), 4) == []


def test_down_every_run_and_missing_value():
    assert len(al.evaluate([DN], ctx(46200, -0.5, -0.08, -0.02), {"last_4h_t_seen": ts(19, 3, 0)}, ts(19, 7), 4)) == 1
    assert al.evaluate([DN], ctx(46200, -0.5, -0.08, 0.01), {}, ts(19, 7), 4) == []   # 보정 전 부호 다름
    assert al.evaluate([DN], ctx(46200, None, -0.08, -0.02), {}, ts(19, 7), 4) == []  # 값 없음


def test_expires_silently():
    st = {"last_4h_t_seen": 0}
    assert al.evaluate([UP], ctx(47100, 1.2), st, ts(21, 9), 4) == []
    assert "flip-up-47000" in st["done"]


def test_reregister_after_expiry_resumes():
    st = {"last_4h_t_seen": 0}
    al.evaluate([UP], ctx(47100, 1.2), st, ts(21, 9), 4)                        # 울리지 않고 만료
    ext = dict(UP, expires="2026-12-22 08:30")
    st["last_4h_t_seen"] = 0
    assert len(al.evaluate([ext], ctx(47100, 1.2), st, ts(21, 10), 4)) == 1     # 만료 연장 → 감시 재개
    st["last_4h_t_seen"] = 0
    assert al.evaluate([ext], ctx(47100, 1.2), st, ts(21, 20), 4) == []         # 이미 울린 id는 다시 울리지 않음


def test_validate_and_dump_roundtrip():
    import yaml
    assert pl.validate_alerts([UP, DN]) == []
    bad = dict(UP, conds=[{"m": "xx", "op": "above", "v": 1}])
    assert pl.validate_alerts([bad])
    assert pl.validate_alerts([dict(UP, expires="12/21 08:30")])
    doc = yaml.safe_load(pl.dump_alerts([UP, DN], now_s=ts(18, 21)))
    assert doc["alerts"][0]["conds"] == UP["conds"] and doc["alerts"][0]["expires"] == "2026-12-21 08:30"
    assert pl.validate_alerts(doc["alerts"]) == []


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("ok")


def test_carry_combo_when_absent():
    existing = {"alerts": [UP, DN, dict(UP, id="flip-old", expires="2026-12-18 08:30"),
                           {"id": "h3-short-40788", "type": "close_4h_below", "level": 40788}]}
    new = [{"id": "h3-short-40788", "type": "close_4h_below", "level": 40788}]
    out = pl.carry_combo(new, existing, ts(19, 12))
    assert [a["id"] for a in out] == ["h3-short-40788", "flip-up-47000", "flip-dn"]   # 만료된 것은 뺀다
    mine = [dict(DN, id="flip-new")]
    assert pl.carry_combo(mine, existing, ts(19, 12)) == mine                        # 새 combo가 있으면 교체


if __name__ == "__main__":
    test_carry_combo_when_absent()
    print("ok2")
