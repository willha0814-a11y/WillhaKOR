"""위약(placebo) 점검: 같은 출구 규칙으로 '아무 날' 진입했을 때와 신호 진입 비교 → 신호 고유 우위 vs 추세·출구 구조 효과."""
import sys; sys.path.insert(0, "/tmp/review")
from core import *
c = load(); c, b4 = build(c); sim = Sim(c, b4)
TC, ATR = b4.tc.values, b4.atr.values
rows = etf_series(); flow = {r["date"]: r["total"] for r in rows}
out = []
for r in rows:
    te = etf_entry_t(r["date"]); j = int(np.searchsorted(sim.T, te))
    if j >= len(sim.T): continue
    k4 = int(np.searchsorted(TC, sim.T[j], side="right")) - 1
    trend = 1 if b4.c.values[k4] > b4.ma200.values[k4] else -1
    d = {"date": r["date"], "sig_t": int(sim.T[j]), "flow": r["total"], "trend": trend}
    for sd in (1, -1):
        x = sim.run(j, sd, 1.5, ATR[k4])
        d[sd] = np.nan if (x is None or x["open"]) else x["R"]
    out.append(d)
df = pd.DataFrame(out)
df["per"] = np.where(df.sig_t < DES1, "설계", "확인")
df["sig"] = np.sign(df.flow) * (df.flow.abs() >= 300)
df["R_sig"] = np.where(df.sig > 0, df[1], np.where(df.sig < 0, df[-1], np.nan))
df["R_trend"] = np.where(df.trend > 0, df[1], df[-1])
df["R_mom"] = np.nan
for per, g in df.groupby("per"):
    print(f"[{per}] 매일 롱 {g[1].mean():+.2f}R · 매일 숏 {g[-1].mean():+.2f}R · 매일 MA200 방향 {g.R_trend.mean():+.2f}R (n{len(g)}) | ETF 신호일(중복 허용) {g.R_sig.mean():+.2f}R (n{g.R_sig.notna().sum()})")
    s = g[g.sig != 0]
    print(f"      신호일 중 MA200 순방향 {s[s.sig == s.trend].R_sig.mean():+.2f}R (n{(s.sig == s.trend).sum()}) · 역방향 {s[s.sig != s.trend].R_sig.mean():+.2f}R (n{(s.sig != s.trend).sum()})")
# 무작위 날짜·같은 방향 비율 위약 (신호 n과 동일, 2000회)
rng = np.random.default_rng(3)
for per, g in df.groupby("per"):
    s = g[g.sig != 0]; n = len(s); pl = (s.sig > 0).mean()
    sims = []
    for _ in range(2000):
        idx = rng.choice(len(g), n); sd = np.where(rng.random(n) < pl, 1, -1)
        v = np.where(sd > 0, g[1].values[idx], g[-1].values[idx]); sims.append(np.nanmean(v))
    sims = np.array(sims)
    print(f"[{per}] 위약(무작위 날·같은 롱 비율) 평균 {sims.mean():+.2f}R, 신호 {s.R_sig.mean():+.2f}R → p≈{(sims >= s.R_sig.mean()).mean():.3f}")
    sims = []
    for _ in range(2000):
        idx = rng.choice(len(g), n); sims.append(np.nanmean(g.R_trend.values[idx]))
    sims = np.array(sims)
    print(f"[{per}] 위약(무작위 날·MA200 방향) 평균 {sims.mean():+.2f}R → p≈{(sims >= s.R_sig.mean()).mean():.3f}")

# H3/H3-S: 4H 마감 무작위 진입, MA200 방향, 같은 SL·트레일
for lab, k in (("H3", 2.0), ("H3-S", 1.5)):
    res = {"설계": [], "확인": []}
    for i in range(0, len(b4), 3):
        if TC[i] < DES0 or np.isnan(b4.ma200.values[i]) or np.isnan(ATR[i]): continue
        sd = 1 if b4.c.values[i] > b4.ma200.values[i] else -1
        if lab == "H3-S" and sd < 0: continue
        j = sim.idx.get(TC[i])
        if j is None: continue
        x = sim.run(j, sd, k, ATR[i])
        if x is None or x["open"]: continue
        res["설계" if TC[i] < DES1 else "확인"].append(x["R"])
    print(f"{lab} 위약(12시간마다 MA200 방향 진입{' 롱만' if lab=='H3-S' else ''}): 설계 {np.mean(res['설계']):+.2f}R n{len(res['설계'])} · 확인 {np.mean(res['확인']):+.2f}R n{len(res['확인'])}")
