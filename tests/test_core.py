"""오프라인 테스트: python -m tests.test_core (인터넷 없이 가짜 데이터로 전체 흐름 확인)"""
import json
import math
import random
import shutil
import tempfile
from pathlib import Path

from monitor import indicators as ind
from monitor import main as mn

NOW = 1796483040  # 2026-12-05 14:24 UTC


def series(gran, n, start_price=60000, drift=-0.0006, seed=1):
    random.seed(seed + gran)
    end = NOW - NOW % gran
    t0 = end - n * gran
    p, out = start_price, []
    for i in range(n):
        o = p
        p = p * math.exp(drift + random.gauss(0, 0.006 * math.sqrt(gran / 3600)))
        h, l = max(o, p) * 1.002, min(o, p) * 0.998
        out.append({"t": t0 + i * gran, "o": o, "h": h, "l": l, "c": p, "v": 100 + random.random() * 50})
    return out


class Fake:
    window = staticmethod(lambda now, h: (now - h * 3600, now))

    def __init__(self, last_price=None):
        self.c1h = series(3600, 288)
        if last_price:
            k = last_price / self.c1h[-1]["c"]
            for c in self.c1h:
                for f in "ohlc":
                    c[f] *= k
        self.c15 = [dict(c, t=c["t"] + 900 * j, v=c["v"] / 4) for c in self.c1h[-6:] for j in range(4)]
        self.cd = series(86400, 210, 90000, -0.002)

    def candles(self, sym, gran, s, e):
        return {3600: self.c1h, 900: self.c15, 86400: self.cd}[gran]

    def ticker(self):
        return {"mark": self.c1h[-1]["c"] + 20, "funding_8h_pct": -0.094, "oi_usd": 1.0e9, "ts": NOW}

    def dvol(self, now):
        return [{"t": now - 86400, "c": 80.0}, {"t": now, "c": 110.0}]

    def options(self):
        return [
            {"name": "BTC-11DEC26-40000-P", "oi": 1693}, {"name": "BTC-25DEC26-45000-P", "oi": 7281},
            {"name": "BTC-11DEC26-55000-C", "oi": 1406}, {"name": "BTC-25DEC26-60000-C", "oi": 7171},
            {"name": "BTC-25DEC26-100000-C", "oi": 6344}, {"name": "BAD-NAME", "oi": 5},
        ]

    def flows(self, now):
        return {"ts": now, "errors": [],
                "etf": {"last": {"date": "2026-12-04", "total": -535.7, "ibit": -528.4}, "sum3": -1200.0, "sum5": -1765.0, "sum7": -2100.0, "days": [], "streak": -2},
                "exch": {"date": "2026-12-04", "net_btc": 27522, "net7_btc": 41000, "z30": 2.3, "inflow_btc": 91853, "inflow_x30": 2.9},
                "okx": {"funding_8h_pct": 0.0029, "ls_ratio": 2.55, "ls_ratio_7d_ago": 3.0,
                        "top_pos": 0.85, "top_pos_7d_ago": 1.1, "top_acct": 1.4, "top_acct_7d_ago": None}}

    def fear_greed(self):
        return [{"value": 9, "label": "Extreme Fear", "t": NOW}]


def main():
    # 1) 지표 단위 테스트
    bars = [{"t": i * 3600, "o": 100, "h": 101, "l": 99, "c": 100, "v": 1} for i in range(8)]
    b4 = ind.resample(bars, 4, now_s=8 * 3600)
    assert len(b4) == 2 and b4[0]["done"] and b4[1]["done"]
    assert ind.parse_option("BTC-7DEC26-52000-C")[1:] == (52000.0, "C")
    assert ind.funding_bucket(-0.094, {"p1": -0.0093, "p5": -0.0023, "p10": -0.0005, "p50": 0.002, "p90": 0.0179, "p95": 0.0268, "p99": 0.0513}) == "≤p1"
    assert abs(ind.rsi([1, 2] * 20) - 50) < 5
    # 레벨 묶음 폭은 0.3×ATR 이하(직전 점 기준 연쇄 묶음 금지 · 12/12 46.0~48.3k 2.2×ATR 묶음 재발 방지)
    lows = [100000 + 25 * i for i in range(40)]  # 25 간격 저점 40개 = 연쇄면 975 폭 1묶음
    fb = []
    for x in lows:
        fb += [{"t": len(fb), "o": x + 500, "h": x + 600, "l": x + 400, "c": x + 500, "v": 1},
               {"t": len(fb) + 1, "o": x + 100, "h": x + 200, "l": x, "c": x + 100, "v": 1},
               {"t": len(fb) + 2, "o": x + 500, "h": x + 600, "l": x + 400, "c": x + 500, "v": 1}]
    _, lb = ind.swing_levels(fb, 1000, 200000)
    assert lb and all(l["high"] - l["low"] <= 300 for l in lb), [(l["low"], l["high"]) for l in lb]

    from monitor import flows as fl
    html = ("<table><tr><th></th><th>IBIT</th><th>FBTC</th><th>Total</th></tr>"
            "<tr><td>03 Dec 2026</td><td>(420.4)</td><td>(203.6)</td><td>(715.6)</td></tr>"
            "<tr><td>04 Dec 2026</td><td>(528.4)</td><td>0.0</td><td>(535.7)</td></tr>"
            "<tr><td>05 Dec 2026</td><td></td><td></td><td>-</td></tr>"
            "<tr><td>06 Dec 2026</td><td>-</td><td></td><td>0.0</td></tr>"
            "<tr><td>Total</td><td>59,948</td><td>9,707</td><td>49,469</td></tr></table>")
    rows = fl.parse_farside(html)
    assert rows == [{"date": "2026-12-03", "total": -715.6, "ibit": -420.4}, {"date": "2026-12-04", "total": -535.7, "ibit": -528.4}], rows
    assert fl._streak([1, -2, -3]) == -2
    es = fl.summarize_etf([{"date": f"d{i}", "total": float(i), "ibit": None} for i in range(1, 9)])
    assert (es["sum3"], es["sum5"], es["sum7"], len(es["days"])) == (21.0, 30.0, 35.0, 7), es
    nf = fl.summarize_netflow([{"date": f"d{i}", "net": float(i % 3 - 1) * 100, "inflow": 1000.0} for i in range(35)] + [{"date": "last", "net": 900.0, "inflow": 3000.0}])
    assert nf["z30"] > 5 and nf["inflow_x30"] == 3.0 and nf["outliers"] == 0, nf
    out = fl.summarize_netflow([{"date": f"d{i}", "net": -200000.0 if i == 30 else 100.0, "inflow": 1000.0} for i in range(35)])
    assert out["outliers"] == 1, out

    # 2) 전체 흐름 (임시 폴더에서)
    tmp = Path(tempfile.mkdtemp())
    shutil.copy(mn.ROOT / "config.yaml", tmp / "config.yaml")
    # 실제 alerts.yaml은 분석마다 바뀌므로 테스트 전용 고정 파일을 쓴다
    shutil.copy(Path(__file__).resolve().parent / "fixtures" / "alerts_test.yaml", tmp / "alerts.yaml")
    old = (mn.ROOT, mn.DATA, mn.OUT)
    mn.ROOT, mn.DATA, mn.OUT = tmp, tmp / "data", tmp / "output"
    sent = []
    try:
        fake = Fake(last_price=42400)
        s1, m1 = mn.run(NOW, fake, sent.append)
        assert s1["atr4"] and s1["levels_above"] and s1["levels_below"]
        assert s1["funding_bucket"] == "≤p1" and "DVOL 급등" in s1["flags"]
        assert s1["options"]["puts"][0]["strike"] == 45000
        assert any("펀딩 극단" in m for m in m1), m1
        assert s1["flows"]["etf"]["sum5"] == -1765.0
        md = (tmp / "output" / "summary.md").read_text()
        assert "3일 합 -1,200.0 · 5일 합 -1,765.0 · 7일 합 -2,100.0" in md, md
        assert "상위 트레이더(고래) 롱/숏 포지션 0.85 (7일 전 1.10) / 계정 1.40" in md
        # 두 번째 실행: 같은 경고는 쿨다운으로 다시 안 감, 가격 알림은 조건 충족 시
        for c in fake.c15[-2:]:
            c["h"] = 45100
        s2, m2 = mn.run(NOW + 900, fake, sent.append)
        assert not any("펀딩 극단" in m for m in m2)
        assert any("45k" in m or "45,000" in m for m in m2), m2
        s3, m3 = mn.run(NOW + 1800, fake, sent.append)
        assert not any("45,000" in m for m in m3), "once 알림이 반복됨"
        # 뉴스: 첫 실행은 기록만, 다음 실행에 새 큰 뉴스가 오면 발송·요약에 기록
        def nf(_feeds, t=[]):  # noqa: B006
            return t, []
        nf.__defaults__[0].append({"id": "a", "title": "Exchange hacked, $900M drained from hot wallet", "link": "",
                                   "source": "CoinDesk", "ts": NOW + 1700, "macro": False})
        mn.run(NOW + 2700, fake, sent.append, news_fetch=nf)
        nf.__defaults__[0].append({"id": "b", "title": "SEC sues Binance, charges founder with fraud", "link": "",
                                   "source": "Reuters", "ts": NOW + 3000, "macro": False})
        s4, m4 = mn.run(NOW + 3600, fake, sent.append, news_fetch=nf)
        assert sum("BTC" in m and "SEC sues" in m for m in m4) == 1, m4
        assert s4["news_recent"][-1]["src"] == "Reuters"
        md = (tmp / "output" / "summary.md").read_text(encoding="utf-8")
        snaps = (tmp / "data" / "snapshots.csv").read_text(encoding="utf-8").splitlines()
        assert len(snaps) == 6
        print(md)
        print("--- 보낸 알림 ---")
        print("\n".join(sent))
        print("--- summary.json 크기:", len(json.dumps(s3, ensure_ascii=False, default=str)), "자")
        print("ALL TESTS PASSED")
    finally:
        mn.ROOT, mn.DATA, mn.OUT = old


def test_full_flow():
    """pytest용: 지표 단위 검사 + 가짜 데이터 전체 흐름(수집→계산→알림→요약)."""
    main()


if __name__ == "__main__":
    main()
