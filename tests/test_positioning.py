"""거래소별 롱/숏 비율 오프라인 테스트: python -m tests.test_positioning"""
import io
import zipfile
from datetime import datetime, timezone

from monitor import main as mn
from monitor import positioning as ps

NOW = int(datetime(2026, 12, 24, 19, 30, tzinfo=timezone.utc).timestamp())
DAY = 86400
D0 = NOW - NOW % DAY
OKX = {"funding_8h_pct": 0.0055, "ls_ratio": 1.46, "ls_ratio_7d_ago": 2.58, "top_pos": 0.98, "top_pos_7d_ago": 0.90,
       "top_acct": 1.18, "top_acct_7d_ago": 1.85}


def _zip(rows):
    head = ("create_time,symbol,sum_open_interest,sum_open_interest_value,count_toptrader_long_short_ratio,"
            "sum_toptrader_long_short_ratio,count_long_short_ratio,sum_taker_long_short_vol_ratio")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("m.csv", "\n".join([head] + rows))
    return b.getvalue()


def fake(missing=()):
    def get(url, params=None, raw=False, tries=2):
        if "bitget" in url:
            if params["period"] == "1h":
                return {"data": [{"longShortAccountRatio": r, "ts": str((NOW - h * 3600) * 1000)} for r, h in (("3.0", 2), ("4.0", 1))]}
            return {"data": [{"longShortAccountRatio": str(k), "ts": str((D0 - k * DAY) * 1000)} for k in range(9, -1, -1)]}
        if "gateio" in url:
            n = params["limit"]
            step = 3600 if params["interval"] == "1h" else DAY
            return [{"time": (NOW if step == 3600 else D0) - k * step, "lsr_account": 1 + k, "top_lsr_size": 1.0, "top_lsr_account": 0.5}
                    for k in range(n - 1, -1, -1)]
        d = url[-14:-4]
        if d in missing:
            return None
        # 마지막 행이 그날의 마지막 시각이 아닐 수 있다
        return _zip([f"{d} 23:55:00,BTCUSDT,1,1,3.0,2.0,1.5,1", f"{d} 22:40:00,BTCUSDT,1,1,9,9,9,1"])
    return get


def run(get):
    orig, ps._get = ps._get, get
    try:
        return ps.collect(NOW)
    finally:
        ps._get = orig


def test_long_pct():
    assert ps.long_pct(1) == 50.0 and ps.long_pct("3") == 75.0 and ps.long_pct(0) == 0.0
    assert ps.long_pct(None) is None and ps.long_pct("") is None


def test_collect_render():
    p = run(fake())
    assert p["errors"] == []
    b, g, n = (p["ex"][k] for k in ("비트겟", "게이트", "바이낸스"))
    assert b["all"] == 80.0 and b["all_7d"] == ps.long_pct(7)           # 7일 전 그날 일봉
    assert g["all"] == 50.0 and g["top_pos"] == 50.0 and round(g["top_acct"], 1) == 33.3
    assert n["date"] == "2026-12-23" and (n["all"], round(n["top_pos"], 1), n["top_acct"]) == (60.0, 66.7, 75.0) and n["all_7d"] == 60.0
    L = mn.render_flows({"ts": NOW, "okx": OKX, "lsr": p})
    assert "수급 기준" in L[0] and L[1].startswith("- 롱 비율(거래소별")
    assert L[2].startswith("  - 전체 계정: OKX 59%(72%) · 비트겟 80%") and "바이낸스[12/23] 60%(60%)" in L[2]
    assert L[3].startswith("  - 고래 금액: OKX 49%(47%) · 게이트") and "비트겟" not in L[3] + L[4]


def test_binance_fallback_and_failure():
    n = run(fake(missing=("2026-12-23", "2026-12-15")))["ex"]["바이낸스"]
    assert n["date"] == "2026-12-22" and "all_7d" not in n               # 전날 파일 없음 → 그 전날, 7일 전 값만 비움

    def down(*a, **k):
        raise RuntimeError("down")
    p = run(down)
    assert p["ex"] == {} and len(p["errors"]) == 3
    L = ps.render(p, OKX)
    assert "전체 계정: OKX 59%" in L[1] and L[-1].startswith("- 롱/숏 비율 조회 실패")
    assert ps.render(None) == [] and ps.render({"ex": {}, "errors": []}, None) == []


if __name__ == "__main__":
    test_long_pct()
    test_collect_render()
    test_binance_fallback_and_failure()
    print("ok")
