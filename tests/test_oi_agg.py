"""거래소 합산 OI 오프라인 테스트: python -m tests.test_oi_agg"""
import json
import tempfile
from pathlib import Path

from monitor import oi_agg as oa

NOW = 1797476400


def test_parsers():
    cg = [
        {"market": "Binance (Futures)", "index_id": "BTC", "contract_type": "perpetual", "open_interest": 4.5e9, "price": "45000", "funding_rate": 0.004},
        {"market": "Binance (Futures)", "index_id": "BTC", "contract_type": "perpetual", "open_interest": 0.9e9, "price": "45000", "funding_rate": 0.01},
        {"market": "Binance (Futures)", "index_id": "ETH", "contract_type": "perpetual", "open_interest": 9e9, "price": "3000"},
        {"market": "Bybit (Futures)", "index_id": "BTC", "contract_type": "futures", "open_interest": 1e9, "price": "45100"},
        {"market": "Bybit (Futures)", "index_id": "BTC", "contract_type": "perpetual", "open_interest": 1.35e9, "price": "45000", "funding_rate": None},
        {"market": "CoinW (Futures)", "index_id": "BTC", "contract_type": "perpetual", "open_interest": 5e9, "price": "45000"},
    ]
    r = oa.parse_coingecko(cg)
    assert set(r) == {"바이낸스", "바이빗"}                       # 군소 거래소·ETH·만기물 제외
    assert round(r["바이낸스"]["btc"]) == 120000 and round(r["바이낸스"]["funding"], 4) == 0.005
    assert round(r["바이빗"]["btc"]) == 30000 and r["바이빗"]["funding"] is None
    o = oa.parse_okx([{"oiCcy": "31000.5"}, {"oiCcy": "600"}], {"fundingRate": "0.0000467"})
    assert round(o["btc"], 1) == 31600.5 and round(o["funding"], 5) == 0.00467
    assert oa.parse_okx([], {}) is None
    b = oa.parse_bitget({"openInterestList": [{"symbol": "BTCUSDT", "size": "36422.7"}]}, [{"fundingRate": "0.0001"}])
    assert b["btc"] == 36422.7 and abs(b["funding"] - 0.01) < 1e-12
    assert oa.parse_bitget({"openInterestList": [{"size": "1"}]}, {"fundingRate": "0.0002"})["funding"] == 0.02   # dict 응답도 처리
    g = oa.parse_gate({"position_size": 406102778, "quanto_multiplier": "0.0001", "funding_rate": "0.0001"})
    assert round(g["btc"], 1) == 40610.3 and abs(g["funding"] - 0.01) < 1e-12
    h = oa.parse_hyperliquid([{"universe": [{"name": "ETH"}, {"name": "BTC"}]}, [{"openInterest": "1"}, {"openInterest": "47844.27", "funding": "0.0000125"}]])
    assert h["btc"] == 47844.27 and abs(h["funding"] - 0.01) < 1e-12        # 1시간 0.00125% → 8시간 0.01%
    assert oa.parse_kraken([{"symbol": "PF_ETHUSD", "openInterest": 9}, {"symbol": "PF_XBTUSD", "openInterest": 3103.3}])["btc"] == 3103.3


def test_type_and_changes():
    assert oa.oi_type(0.1, -0.2) == "중립" and oa.oi_type(1.2, 1.9) == "가격↑OI↑"
    assert oa.oi_type(-1, 2) == "가격↑OI↓" and oa.oi_type(1, -2) == "가격↓OI↑" and oa.oi_type(-1, -2) == "가격↓OI↓"
    hist = [{"t": NOW - 3600 - 300, "p": 44000, "ex": {"바이낸스": 100000, "OKX": 30000, "게이트": 40000}},
            {"t": NOW - 4 * 3600, "p": 45000, "ex": {"바이낸스": 101000, "OKX": 30000}}]
    now = {"t": NOW, "p": 44880, "ex": {"바이낸스": 101000, "OKX": 30300, "비트겟": 36000}}
    c = oa.changes(hist, now)
    # 1h: 비트겟(과거 없음)·게이트(지금 없음) 제외 → 공통 2곳 비교
    assert c["1h"]["n"] == 2 and round(c["1h"]["oi"], 3) == round((131300 / 130000 - 1) * 100, 3)
    assert c["1h"]["type"] == "가격↑OI↑" and c["4h"]["type"] == "중립"
    assert c["24h"] is None and c["7d"] is None


def test_build_render_and_history():
    ex = {"바이낸스": {"btc": 120000, "funding": 0.005}, "OKX": {"btc": 30000, "funding": 0.004},
          "비트겟": {"btc": 0, "funding": 0.01}, "데리빗": {"btc": 17600, "funding": None}}
    old = [{"t": NOW - 9 * 86400, "p": 1, "ex": {"OKX": 1}}, {"t": NOW - 3600, "p": 44000, "ex": {"바이낸스": 118000, "OKX": 30000}}]
    b, hist = oa.build(ex, 45000, NOW, old)
    assert len(hist) == 2 and hist[-1]["t"] == NOW                       # 8일 넘은 기록 삭제
    assert b["total_btc"] == 167600 and "비트겟" in b["missing"]          # OI 0은 누락 처리
    assert round(b["w_funding"], 4) == round((120000 * 0.005 + 30000 * 0.004) / 150000, 4)
    assert b["share"][0][0] == "바이낸스"
    L = oa.render(b)
    assert L[0].startswith("- 합산 OI(BTC 무기한 3곳") and "$7.54B" in L[0] and "OI 가중 펀딩" in L[0]
    assert "1h +1.35%" in L[1] and "4h 기록 쌓는 중" in L[1] and "누락" in L[2]
    assert oa.render({"ts": NOW, "errors": ["x"]})[0].startswith("- 합산 OI 조회 실패")
    assert oa.render(None) == []


def test_collect_offline():
    orig_fetch = oa.fetch_all
    oa.fetch_all = lambda d, p: ({"OKX": {"btc": 30000, "funding": 0.004}, "데리빗": {"btc": d / p, "funding": None}}, ["게이트(down)"])
    try:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            b1 = oa.collect(NOW - 3600, d, 44000, 0.79e9)
            b2 = oa.collect(NOW, d, 45000, 0.80e9)
            hist = json.loads((d / "oi_agg.json").read_text(encoding="utf-8"))["hist"]
    finally:
        oa.fetch_all = orig_fetch
    assert len(hist) == 2 and b1["chg"]["1h"] is None and b2["chg"]["1h"] is not None
    assert b2["errors"] == ["게이트(down)"]


if __name__ == "__main__":
    test_parsers()
    test_type_and_changes()
    test_build_render_and_history()
    test_collect_offline()
    print("ok")
