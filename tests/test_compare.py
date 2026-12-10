"""대회 vs 메인 비교 오프라인 테스트: python -m tests.test_compare"""
import json
import tempfile
from pathlib import Path

from monitor import compare as cp

T0 = 1796000000 - 1796000000 % 14400


def make(tmp):
    d, o = tmp / "data", tmp / "output"
    d.mkdir()
    o.mkdir()
    # 하락 후 반등 → 숏 진입 후 하락
    b4, p = [], 60000
    for i in range(60):
        p += -150 if i < 40 else (120 if i < 50 else -200)
        b4.append({"t": T0 + i * 14400, "o": p, "h": p + 300 + (200 if i % 7 == 0 else 0), "l": p - 300, "c": p, "v": 100})
    b1 = [{"t": b["t"] + k * 3600, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": 25} for b in b4 for k in range(4)]
    (o / "bars_4h.json").write_text(json.dumps(b4))
    (o / "bars_1h.json").write_text(json.dumps(b1))
    (o / "summary.json").write_text(json.dumps({"daily": {"ma50": 70000, "ma200": 72000}}))
    (o / "contest.json").write_text(json.dumps({"basis": 100}))
    entry_t = cp.et(T0 + 50 * 14400).replace("/", "-")
    t_str = "2026-" + entry_t
    (d / "contest_trades.csv").write_text(
        "id,order_et,symbol,side,order,price,sl,tp,qty,status,fill_et,exit_et,exit_price,pnl_usd,note\n"
        f"T1,{t_str},MBTZ2026,숏,지정가,{b4[50]['c'] + 100},{b4[50]['c'] + 1300},,2,체결(보유),,,,,\n"
        f"T0,{t_str},MBTZ2026,숏,지정가,1,2,,1,취소,,,,0,\n", encoding="utf-8")
    (d / "contest_shadow.csv").write_text(
        "id,created_et,source,setup,side,order,entry,sl,tp1,tp2,qty,expire_et,flat_by_et,status,fill_et,exit_et,exit_price,r,pnl_usd,note\n"
        f"C1,{t_str},수동,A,롱,지정가,{b4[50]['c']},{b4[50]['c'] - 500},,,4,,,청산(시각),{t_str},,,-0.07,-18,\n", encoding="utf-8")
    (d / "contest_state.yaml").write_text("start_equity: 25000\nequity: 25300\nopen_position: {id: T1}\n", encoding="utf-8")
    return d, o


def test_build():
    tmp = Path(tempfile.mkdtemp())
    d, o = make(tmp)
    rows, basis = cp.build(d, o)
    assert basis == 100 and [r["id"] for r in rows] == ["T1", "C1"], rows
    t1 = rows[0]
    assert abs(t1["pnl_usd"] - 300) < 1e-6 and abs(t1["R"] - 300 / 240) < 1e-6, t1   # 위험 1200pt × 2 × 0.1
    assert t1["main_sl"] > t1["entry_spot"] and t1["verdict"]
    assert rows[1]["verdict"].startswith("제외: 역추세"), rows[1]
    L = cp.render(rows, basis)
    assert L[0].startswith("# 대회 진입 vs 메인 규칙") and any("T1" in x for x in L)


if __name__ == "__main__":
    test_build()
    print("ok")
