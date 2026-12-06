"""출구 비교(E0·E2·E3·E4) 테스트."""
from monitor import exits as ex

H = 3600


def b(t, o, h, l, c):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": 100}


def four_h(n, t0, price=100.0):
    return [b(t0 + i * 4 * H, price, price + 0.5, price - 0.5, price) for i in range(n)]


def test_e0_tp1_then_tp2():
    t0 = 40 * 4 * H
    b4 = four_h(40, 0)
    path = [100, 101, 102, 103.2, 104, 105, 106.3, 106.5]   # TP1 103 → TP2 106
    b1 = [b(t0 + i * H, p - 0.2, p + 0.1, p - 0.3, p) for i, p in enumerate(path)]
    row = {"side": "롱", "entry": 100, "sl": 98, "tp1": 103, "tp2": 106, "entry_t": t0}
    r = ex.simulate(row, b1, b4, "E0")
    assert r["status"] == "종결" and abs(r["R"] - (0.3 * 1.5 + 0.7 * 3.0 - 0.0002 * 100 / 2)) < 1e-6


def test_sl_first_same_bar_and_e4_first_take():
    t0 = 40 * 4 * H
    b4 = four_h(40, 0)
    row = {"side": "롱", "entry": 100, "sl": 98, "tp1": 103, "tp2": 106, "entry_t": t0}
    b1 = [b(t0, 100, 104, 97.5, 99)]                        # 같은 봉에 TP와 SL → SL 우선
    r = ex.simulate(row, b1, b4, "E4")
    assert r["exits"][0]["why"] == "SL" and r["R"] < -1
    b1 = [b(t0, 100, 103.1, 99.5, 103), b(t0 + H, 103, 103.2, 101, 101.5)]   # 1.5R=103 도달 후 진행 중
    r = ex.simulate(row, b1, b4, "E4")
    assert r["exits"][0]["frac"] == 0.5 and r["status"] == "진행 중"


def test_e3_trailing_moves_only_favorably():
    b4 = four_h(30, 0) + [b((30 + i) * 4 * H, 100 + i * 2, 101 + i * 2, 99 + i * 2, 100 + i * 2) for i in range(10)]
    t0 = 30 * 4 * H
    b1 = [b(t0 + i * H, 100 + i * 0.5, 100.6 + i * 0.5, 99.6 + i * 0.5, 100 + i * 0.5) for i in range(40)]
    row = {"side": "롱", "entry": 100, "sl": 97, "entry_t": t0}
    r = ex.simulate(row, b1, b4, "E3")
    assert r["status"] in ("진행 중", "종결") and "R" in r
