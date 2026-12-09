import sys, itertools, numpy as np, pandas as pd
sys.path.insert(0, sys.argv[3]); from lib import *
c, h4 = load(sys.argv[1], sys.argv[2]); sim = Sim(c, h4)
H, L, CL, ATR, TC = h4.h.values, h4.l.values, h4.c.values, h4.atr.values, h4.tc.values
P5, P95 = -0.0023, 0.0268
out = []
def rec(fam, name, rows):
    a, b = summ(rows); live = [r for t,r in rows if t >= pd.Timestamp("2026-11-25", tz="UTC")]
    out.append(dict(fam=fam, name=name, na=len(a), ra=a.mean() if len(a) else np.nan, nb=len(b), rb=b.mean() if len(b) else np.nan, rows=rows))

# ---------- A: 단기 돌파(Donchian N) · 필터 · 출구 ----------
def fam_a(N, side, filt, k, m, mode="trail", fee=0.0001, retest=False):
    rows = []; busy = 0
    for i in range(N+1, len(h4)):
        if TC[i] < busy: continue
        lvl = H[i-N:i].max() if side > 0 else L[i-N:i].min()
        if not ((CL[i] > lvl) if side > 0 else (CL[i] < lvl)): continue
        ma200, ma50, f24 = h4.ma200[i], h4.ma50[i], h4.f24[i]
        if np.isnan(ma200): continue
        if filt == "MA200순" and not ((CL[i] > ma200) if side > 0 else (CL[i] < ma200)): continue
        if filt == "역추세" and not ((CL[i] < ma50 and CL[i] < ma200) if side > 0 else (CL[i] > ma50 and CL[i] > ma200)): continue
        if filt == "펀딩극단" and not ((h4.f24[i] <= P5) if side > 0 else (h4.f24x[i] >= P95)): continue
        if filt == "낙폭20" :
            hi20 = H[max(0,i-120):i].max(); lo20 = L[max(0,i-120):i].min()
            if not ((CL[i] < hi20*0.85) if side > 0 else (CL[i] > lo20*1.15)): continue
        e = None
        if retest:   # 돌파 레벨 지정가, 24h 유효
            j0 = sim.idx.get(TC[i]); 
            if j0 is None: continue
            hit = None
            for jj in range(j0, min(j0+24, len(sim.T))):
                if (sim.L[jj] <= lvl) if side > 0 else (sim.H[jj] >= lvl): hit = jj; break
            if hit is None: continue
            t_e = sim.T[hit]; e = lvl
        else: t_e = TC[i]
        base = e if e is not None else sim.O[sim.idx.get(t_e, 0)]
        sl = base - side*k*ATR[i]
        r = sim.run(t_e, side, e, sl, mode, ATR[i], m=m, fee=fee)
        if r is None: continue
        rows.append((h4.dt[i], r[0])); busy = r[1] if r[1] > 0 else 9e18
    return rows
for N, side, filt, k, m in itertools.product([18,30,42,60], [1,-1], ["없음","MA200순","역추세","펀딩극단","낙폭20"], [1.5,2.0], [3,4]):
    rec("A돌파", f"{'롱' if side>0 else '숏'} N{N//6}일 {filt} SL{k} T{m}", fam_a(N, side, filt, k, m))

# ---------- B: 투매/과열 후 구조 전환 ----------
def fam_b(side, D, K, mode, tp_r=2.0, rsi_max=None, fee=0.0001):
    rows = []; busy = 0
    for i in range(130, len(h4)):
        if TC[i] < busy: continue
        if np.isnan(h4.ma200[i]): continue
        w = slice(i-30, i+1)
        if side > 0:
            lo5 = L[w].min(); lo20p = L[i-150:i-30].min(); hi20 = H[i-120:i].max()
            if not (lo5 <= lo20p and lo5 < hi20*(1-D)): continue      # 최근 5일 안에 20일 신저가 + 고점 대비 D 이상 하락
            if rsi_max and not (h4.rsi[i] <= rsi_max): continue
            lh = H[i-K:i].max()
            if not (CL[i] > lh and CL[i-1] <= lh): continue                # 직전 K봉 고점(되돌림 고점) 첫 돌파
            sl = min(lo5 - 0.5*ATR[i], CL[i] - ATR[i])
        else:
            hi5 = H[w].max(); hi20p = H[i-150:i-30].max(); lo20 = L[i-120:i].min()
            if not (hi5 >= hi20p and hi5 > lo20*(1+D)): continue
            if rsi_max and not (h4.rsi[i] >= 100-rsi_max): continue
            ll = L[i-K:i].min()
            if not (CL[i] < ll and CL[i-1] >= ll): continue
            sl = max(hi5 + 0.5*ATR[i], CL[i] + ATR[i])
        r = sim.run(TC[i], side, None, sl, mode, ATR[i], m=3, tp_r=tp_r, fee=fee)
        if r is None: continue
        rows.append((h4.dt[i], r[0])); busy = r[1] if r[1] > 0 else 9e18
    return rows
for side, D, K, (mode, tpr), rs in itertools.product([1,-1], [0.10,0.15,0.20], [6,12,18], [("trail",0),("tp",2.0),("tp",3.0)], [None, 35]):
    rec("B구조전환", f"{'롱' if side>0 else '숏'} 낙폭{int(D*100)} K{K//6}일 {mode}{tpr or ''} RSI{rs or '-'}", fam_b(side, D, K, mode, tpr, rs))

# ---------- C: 돌파 레벨 리테스트 지정가 (A 대비) ----------
for N, side, filt in itertools.product([18,30,42,60], [1,-1], ["없음","MA200순","역추세"]):
    rec("C리테스트", f"{'롱' if side>0 else '숏'} N{N//6}일 {filt} SL1.5 T3", fam_a(N, side, filt, 1.5, 3, retest=True))

import pickle; pickle.dump(out, open(sys.argv[4], "wb"))
df = pd.DataFrame([{k:v for k,v in o.items() if k!="rows"} for o in out])
df["both"] = (df.ra > 0) & (df.rb > 0)
for fam, g in df.groupby("fam"):
    print(f"== {fam}: 변형 {len(g)} · 양 구간 + {g.both.sum()} · 설계 평균 {g.ra.mean():+.2f} · 확인 평균 {g.rb.mean():+.2f}")
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 400)
print(df.drop(columns=["both"]).round(2).to_string())
