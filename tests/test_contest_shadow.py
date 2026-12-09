from monitor import contest_shadow as sh

T0 = sh.ts("2026-12-09 10:00")


def bar(i, o, h, l, c):
    return {"t": T0 + i * 1800, "o": o, "h": h, "l": l, "c": c}


def row(**k):
    base = {f: "" for f in sh.FIELDS}
    base.update(id="X", created_et="2026-12-09 10:00", source="t", setup="A", side="롱", order="지정가",
                entry="100", sl="90", tp1="110", tp2="120", qty="1", status="대기")
    base.update(k)
    return base


def test_limit_long_tp2():
    bars = [bar(1, 105, 106, 99, 101), bar(2, 101, 112, 100, 111), bar(3, 111, 121, 110, 120)]
    r = sh.evaluate(row(), bars, T0 + 4 * 1800)
    assert r["status"] == "익절(TP2)" and float(r["r"]) == 1.5


def test_expire_after_8h():
    bars = [bar(i, 105, 106, 104, 105) for i in range(1, 20)]
    r = sh.evaluate(row(), bars, T0 + 20 * 1800)
    assert r["status"] == "만료"


def test_breakeven_after_tp1_short():
    bars = [bar(1, 95, 101, 94, 99), bar(2, 99, 99, 89, 90), bar(3, 90, 101, 90, 100)]
    r = sh.evaluate(row(side="숏", entry="100", sl="110", tp1="90", tp2="80"), bars, T0 + 4 * 1800)
    assert r["status"] == "본전(TP1 후)" and float(r["r"]) == 0.5


def test_flat_by_close():
    bars = [bar(1, 101, 101, 99, 100), bar(2, 100, 104, 100, 104), bar(3, 104, 105, 103, 104)]
    r = sh.evaluate(row(flat_by_et="2026-12-09 11:30"), bars, T0 + 4 * 1800)
    assert r["status"] == "청산(시각)" and float(r["r"]) == 0.4
