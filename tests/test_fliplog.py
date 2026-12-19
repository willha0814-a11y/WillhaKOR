"""판단 전환 발동 기록·채점 테스트."""
from monitor import alerts as al
from monitor import fliplog as fl

H = 3600


def test_hit_recorded_in_state():
    r = {"id": "flip-dn-x", "type": "combo", "level": 46000, "conds": [{"m": "cb_prem", "op": "below", "v": -0.05}]}
    st = {}
    out = al.evaluate([r], {"price": 46000, "atr4": 1000, "cb_prem": -0.1, "high_since_last": 1, "low_since_last": 1}, st, 1000, 4)
    assert out and st["flip_hits"][0]["dir"] == -1 and st["flip_hits"][0]["vals"]["cb_prem"] == -0.1


def test_score_down_flip():
    t0 = 100 * H
    bars = [{"t": t0 + i * H, "o": 0, "h": 46000 + 100 - i * 10, "l": 46000 - 200 - i * 20, "c": 46000 - i * 20} for i in range(80)]
    h = {"id": "flip-dn-x", "t": t0, "price": 46000, "atr": 1000, "dir": -1}
    assert fl.score_hit(h, bars, t0 + 50 * H) is None                    # 72h 전
    r = fl.score_hit(h, bars, t0 + 80 * H)
    assert r["hit"] and r["r24"] == 0.46 and r["r72"] == 1.42 and r["mae"] == 0.1
    allr, new, _ = fl.run({"flip_hits": [h]}, bars, [], t0 + 80 * H)
    assert len(new) == 1 and fl.run({"flip_hits": [h]}, bars, allr, t0 + 90 * H)[1] == []
    assert fl.summarize(allr)["hit_rate"] == 1.0


if __name__ == "__main__":
    test_hit_recorded_in_state()
    test_score_down_flip()
    print("ok")
