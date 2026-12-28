"""보유 현황 30분 알림 테스트: python -m pytest -q tests/test_position.py"""
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import plan as pl
from monitor import position as ps

ET = ZoneInfo("America/New_York")
CFG = {"position_report": {"enabled": True, "interval_min": 30, "max_days": 14}, "quiet_hours_et": [23, 7]}
RULE = {"id": "disc-short-48141", "type": "price_above", "level": 48141, "kind": "진입 검토", "side": "숏",
        "plan": {"scenario": "[재량-레벨] 48.1k 저항 숏", "side": "숏", "order": "Sell 지정가 48,141",
                 "entry": 48141, "sl": 48820, "tp1": 46410, "qty": 0.0182}}


def t(h, m):
    return int(datetime(2026, 12, 12, h, m, 20, tzinfo=ET).timestamp())


def ctx(price, hi=None, lo=None):
    return {"price": price, "high_since_last": hi or price, "low_since_last": lo or price}


def test_start_report_and_tp():
    st = {"positions": {}}
    now = t(9, 30)
    ps.start([RULE], {"disc-short-48141"}, st, ctx(48150), now)
    p = st["positions"]["disc-short-48141"]
    assert p["entry"] == 48141 and p["lev"] == 5
    assert ps.run(st, ctx(48150), now, CFG) == []            # 진입 실행에서는 현황 없음
    assert ps.run(st, ctx(48000), t(9, 45), CFG) == []       # 같은 30분 구간
    out = ps.run(st, ctx(47900, 48050, 47880), t(10, 0), CFG)
    assert len(out) == 1 and not out[0][1]
    txt = out[0][0]
    head = txt.split("\n")[0]
    assert head == "📊 +$4 · 숏 +2.5% · SL까지 1.9%"       # 팝업용 짧은 제목: 금액이 맨 앞
    assert "현재: 47,900" in txt and "(+0.50%)" in txt and "SL 48,820" in txt and "48.1k 저항 숏" in txt
    assert ps.log_title(txt) == "📊 보유 현황 | 숏 +2.5% · SL까지 1.9%"   # 공개 기록에는 금액 없음
    assert ps.log_title("📊 -$1,234 · 롱 -5.0%\nx") == "📊 보유 현황 | 롱 -5.0%"
    assert ps.log_title("🔴 보유 관리 | x\ny") == "🔴 보유 관리 | x"
    assert ps.run(st, ctx(47800), t(10, 15), CFG) == []
    out = ps.run(st, ctx(46500, 47000, 46400), t(10, 30), CFG)   # TP1(전량) 도달 → 종료
    assert out[0][0].startswith("⏹ 보유 추적 종료") and "TP 46,410" in out[0][0]
    assert st["positions"] == {} and "disc-short-48141" in st["positions_closed"]
    ps.start([RULE], {"disc-short-48141"}, st, ctx(48150), t(11, 0))   # 종료된 id는 다시 등록 안 함
    assert st["positions"] == {}


def test_sl_backfill_quiet_close():
    st = {"fired": {"disc-short-48141": t(9, 30)}}           # positions 키 없음 = 첫 실행 → 최근 발송분 등록
    ps.start([RULE], set(), st, ctx(48050), t(9, 45))
    assert "disc-short-48141" in st["positions"]
    out = ps.run(st, ctx(48900, 48950, 48700), t(10, 0), CFG)
    assert "SL 48,820 도달" in out[0][0] and "-1.41%" in out[0][0]
    # 수면 시간 무음 + position_close
    st = {"positions": {}}
    ps.start([RULE], {"disc-short-48141"}, st, ctx(48150), t(5, 0) - 86400 * 0)
    out = ps.run(st, ctx(48100), t(5, 30), CFG)
    assert out and out[0][1] is True
    out = ps.run(st, ctx(48100), t(5, 45), CFG, {"position_close": "disc-short-48141"})
    assert out[0][0].startswith("⏹") and st["positions"] == {}


def test_manual_and_meta_validation():
    st = {}
    meta = {"position": {"side": "롱", "entry": 47000, "sl": 46000, "tp1": 48000, "tp2": 49000, "qty": 0.01}}
    ps.run(st, ctx(47000), t(12, 5), CFG, meta)
    pid = "manual-롱-47000"
    assert pid in st["positions"]
    out = ps.run(st, ctx(48100, 48100, 47500), t(12, 30), CFG, meta)
    assert out[0][0].startswith("🎯 TP1 도달") and out[1][0].startswith("📊")
    assert pl.validate_meta(meta) == [] and pl.validate_meta({"position_close": "전체"}) == []
    assert pl.validate_meta({"position": {"side": "x", "entry": 1}})
    text = pl.dump_alerts([], now_s=t(12, 0), meta=meta)
    import yaml
    assert yaml.safe_load(text)["position"]["entry"] == 47000


def test_manual_update_existing():
    st = {}
    meta = {"position": {"id": "d1", "side": "숏", "entry": 48084, "sl": 48450, "tp1": 46410, "qty": 0.03}}
    ps.run(st, ctx(47000), t(12, 5), CFG, meta)
    meta["position"]["tp1"] = 45800
    out = ps.run(st, ctx(46200, 46400, 46100), t(12, 30), CFG, meta)
    assert "d1" in st["positions"] and st["positions"]["d1"]["tp1"] == 45800
    assert not any(o[0].startswith("⏹") for o in out)
    out = ps.run(st, ctx(45790, 46000, 45790), t(13, 0), CFG, meta)
    assert out[0][0].startswith("⏹") and "45,800" in out[0][0]
