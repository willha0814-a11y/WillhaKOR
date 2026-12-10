"""포지션 1개 순차 선택까지 동일하게 적용한 위약: 신호 시각을 무작위 시각으로 바꿔 같은 수만큼 뽑고 one_pos 적용."""
import sys, pickle; sys.path.insert(0, "/tmp/review")
from core import *
c = load(); c, b4 = build(c); sim = Sim(c, b4)
TC, ATR = b4.tc.values, b4.atr.values
ALL = pickle.load(open("/tmp/review/trades.pkl", "rb"))["ALL"]
rng = np.random.default_rng(7)
# 후보 진입 풀: 4H 마감마다 롱·숏 거래를 미리 계산
pool = {}
for i in range(len(b4)):
    if TC[i] < DES0 - 86400 or np.isnan(ATR[i]) or np.isnan(b4.ma200.values[i]): continue
    j = sim.idx.get(TC[i])
    if j is None: continue
    tr = b4.c.values[i] > b4.ma200.values[i]
    for k in (1.5, 2.0):
        for sd in (1, -1):
            x = sim.run(j, sd, k, ATR[i])
            if x is None: continue
            pool[(i, k, sd)] = dict(entry_t=int(TC[i]), sig_t=int(TC[i]), side=sd, trend=tr, strat="P", **x)
def test(name, k, real, mode):
    real = [t for t in real]
    for per, lo, hi in (("설계", DES0, DES1), ("확인", DES1, 9e18)):
        rs = [t for t in real if lo <= t["sig_t"] < hi]
        obs = np.mean([t["R"] for t in one_pos(rs) if not t["open"]])
        n = len(rs); pl = np.mean([t["side"] > 0 for t in rs])
        keys = [key for key in pool if key[1] == k and lo <= pool[key]["sig_t"] < hi]
        bars = sorted({key[0] for key in keys})
        vals = []
        for _ in range(1000):
            bi = rng.choice(bars, n, replace=False)
            sel = []
            for b in bi:
                if mode == "ratio": sd = 1 if rng.random() < pl else -1
                elif mode == "trend": sd = 1 if pool.get((b, k, 1), {}).get("trend", True) else -1
                elif mode == "long": sd = 1
                if (b, k, sd) in pool: sel.append(pool[(b, k, sd)])
            vals.append(np.mean([t["R"] for t in one_pos(sel) if not t["open"]]))
        vals = np.array(vals)
        print(f"{name} [{per}] 실제 {obs:+.2f}R · 위약({mode}) 평균 {vals.mean():+.2f}R [5~95% {np.percentile(vals,5):+.2f},{np.percentile(vals,95):+.2f}] · p≈{(vals >= obs).mean():.3f}")
test("S4", 1.5, ALL["S4"], "ratio"); test("S4", 1.5, ALL["S4"], "trend")
test("H3", 2.0, ALL["H3"], "trend"); test("H3-S", 1.5, ALL["H3-S"], "long"); test("H3-S숏", 1.5, ALL["H3-S숏"], "ratio")
