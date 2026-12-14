"""비대칭 카드·크기 판단 채점 테스트."""
from monitor import asym

H = 3600


def b(t, h, l, c):
    return {"t": t, "o": c, "h": h, "l": l, "c": c, "v": 1}


def test_excursions_atr_multiples_and_done():
    bars = [b(i * H, 100 + i, 100 - i, 100) for i in range(80)]
    r = asym.excursions(bars, 0, 100, 10, hours=72)
    assert r["done"] and r["up"] == 7.1 and r["dn"] == 7.1
    r = asym.excursions(bars, 70 * H, 100, 10, hours=72)
    assert not r["done"] and r["bars"] == 10


def test_p_reach_and_quant():
    xs = sorted([0.5, 1, 2, 3, 4])
    assert asym.p_reach(xs, 3) == 0.4 and asym.p_reach(xs, 0.1) == 1.0 and asym.p_reach([], 1) is None
    assert asym.quant([1, 2, 3, 4, 5], 0.5) == 3


def test_to_4h_et_alignment():
    # 2026-12-14 03:00 ET = 08:00 UTC → 03·04·05·06시 1H가 한 4H 봉
    from datetime import datetime
    t0 = int(datetime(2026, 12, 14, 3, 0, tzinfo=asym.ET).timestamp())
    bars = [b(t0 + i * H, 10 + i, 9, 10 + i) for i in range(4)]
    out = asym.to_4h(bars)
    assert len(out) == 1 and out[0]["t"] == t0 and out[0]["h"] == 13 and out[0]["c"] == 13


def test_regime_skips_open_bar_and_card_keys():
    bars4 = [{"t": i * 4 * H, "o": 100, "h": 101, "l": 99, "c": 100} for i in range(40)]
    now = 40 * 4 * H  # 마지막 봉(39) 마감 시각과 같음 → 포함
    reg = asym.regime(90, 95, bars4 + [{"t": 40 * 4 * H, "o": 100, "h": 150, "l": 50, "c": 100}], now=now)
    assert reg["below"] and reg["ratio"] == 1.0 and not reg["contract"]
    stats = {"below_normal": {"설계": {"n": 3, "up_q": [1], "dn_q": [1], "up_sorted": [1, 2, 3], "dn_sorted": [1, 2, 4]}}}
    c = asym.card(stats, reg, 100, 2, dvol=60, tp=("숏", 3))
    assert c["halves"]["설계"]["p_tp"] == round(1 / 3, 3) and c["opt3d"]["up"] > 100


if __name__ == "__main__":
    n = 0
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            n += 1
            print("ok", name)
    print(f"모두 통과 ({n}개)")
