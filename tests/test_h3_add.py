"""H3 불타기 섀도(v15.1.0) 오프라인 테스트: python -m tests.test_h3_add"""
from monitor import main as mm
from monitor import plan as pl

CFG = {"h3_add": {"enabled": True, "max_adds": 2, "mode": "섀도"}}
SG = {"t": 0, "side": "롱", "close": 100000, "level": 99000, "atr": 1500, "sl": 97000, "sl_pct": 3.0, "skip": False}


def trail(sl, entry=95000, side="롱"):
    return {"label": "H3", "side": side, "entry_time": "2026-12-01 11:00", "sl": sl, "mult": 3, "entry": entry}


def test_be_and_limit():
    st = {}
    m = mm.h3_add_check(trail(96000), SG, st, CFG)
    assert "H3+ 불타기(섀도)" in m and "섀도 기록만" in m and "97,000" in m and "1/2" in m, m
    m2 = mm.h3_add_check(trail(96000), SG, st, CFG)
    assert "2/2" in m2 and "섀도 기록만" in m2
    m3 = mm.h3_add_check(trail(96000), SG, st, CFG)
    assert "추가 없음" in m3 and "최대 2회" in m3, m3


def test_not_breakeven_or_other():
    m = mm.h3_add_check(trail(93000), SG, {}, CFG)
    assert "추가 없음" in m and "본전 미도달" in m, m
    assert mm.h3_add_check(trail(96000, side="숏"), SG, {}, CFG) is None      # 반대 방향 → 일반 H3 알림
    assert mm.h3_add_check(None, SG, {}, CFG) is None
    assert mm.h3_add_check({**trail(96000), "label": "S4"}, SG, {}, CFG) is None
    assert "진입가(entry) 없음" in mm.h3_add_check({k: v for k, v in trail(96000).items() if k != "entry"}, SG, {}, CFG)
    assert mm.h3_add_check(trail(96000), SG, {}, {"h3_add": {"enabled": False}}) is None


def test_trail_entry_key():
    import yaml
    doc = yaml.safe_load(pl.dump_alerts([], now_s=1, meta={"trail": trail(96000)}))
    assert doc["trail"]["entry"] == 95000      # YAML 왕복에서 진입가 유지(없으면 불타기 섀도 판정 불가)
    assert pl.validate_meta({"trail": trail(96000)}) == []
    assert pl.validate_meta({"trail": {**trail(96000), "entry": "x"}})


if __name__ == "__main__":
    test_be_and_limit()
    test_not_breakeven_or_other()
    test_trail_entry_key()
    print("ok")
