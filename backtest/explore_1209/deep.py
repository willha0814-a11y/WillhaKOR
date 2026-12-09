import sys, numpy as np, pandas as pd
sys.path.insert(0, sys.argv[3]); from lib import *
c, h4 = load(sys.argv[1], sys.argv[2]); sim = Sim(c, h4)
H, L, CL, ATR, TC = h4.h.values, h4.l.values, h4.c.values, h4.atr.values, h4.tc.values
ma50s = pd.Series(h4.ma50.values); ma200 = h4.ma200.values; slope = (pd.Series(ma200) - pd.Series(ma200).shift(6*20)).values
def sig(N, side, filt):
    s = []
    for i in range(N+1, len(h4)):
        if np.isnan(ma200[i]): continue
        lvl = H[i-N:i].max() if side > 0 else L[i-N:i].min()
        if not ((CL[i] > lvl) if side > 0 else (CL[i] < lvl)): continue
        ok = {"MA200순": (CL[i] > ma200[i]) if side > 0 else (CL[i] < ma200[i]),
              "MA50순": (CL[i] > h4.ma50[i]) if side > 0 else (CL[i] < h4.ma50[i]),
              "MA50·200순": ((CL[i] > h4.ma50[i]) and (CL[i] > ma200[i])) if side > 0 else ((CL[i] < h4.ma50[i]) and (CL[i] < ma200[i])),
              "MA200기울기": (slope[i] > 0) if side > 0 else (slope[i] < 0),
              "없음": True}[filt]
        if ok: s.append(i)
    return s
def bt(sigs, side, k, m, fee=0.0001, busy0=0, tag=""):
    rows = []; busy = busy0
    for i in sigs:
        if TC[i] < busy: continue
        e = sim.O[sim.idx[TC[i]]] if TC[i] in sim.idx else None
        if e is None: continue
        r = sim.run(TC[i], side, None, e - side*k*ATR[i], "trail", ATR[i], m=m, fee=fee)
        if r is None: continue
        rows.append((h4.dt[i], r[0], TC[i], r[1] if r[1] > 0 else 9e18)); busy = rows[-1][3]
    return rows
def show(name, rows):
    a = np.array([r for t,r,*_ in rows if START <= t < SPLIT]); b = np.array([r for t,r,*_ in rows if t >= SPLIT])
    print(f"{name:34s} 설계 {fmt(a)}R | 확인 {fmt(b)}R")
    return a, b
print("### 1. 추세 필터 비교 (N7일·SL1.5·T3)")
for side in (1,-1):
    for f in ["없음","MA200순","MA50순","MA50·200순","MA200기울기"]:
        show(f"{'롱' if side>0 else '숏'} {f}", bt(sig(42, side, f), side, 1.5, 3))
print("### 2. 후보 롱 MA200순 N5/7/10 · 수수료 0.05%·연도별·CI")
rng = np.random.default_rng(0)
for N in (30, 42, 60):
    rows = bt(sig(N, 1, "MA200순"), 1, 1.5, 3); a, b = show(f"롱 N{N//6}일 MA200순", rows)
    show(f"  └ 수수료 0.05%", bt(sig(N, 1, "MA200순"), 1, 1.5, 3, fee=0.0005))
    allr = np.r_[a, b]; bs = [rng.choice(allr, len(allr)).mean() for _ in range(5000)]
    yr = pd.Series([r for t,r,*_ in rows if t >= START], index=[t.year for t,r,*_ in rows if t >= START]).groupby(level=0).agg(["size","mean","sum"]).round(2)
    print(f"  └ 90%CI {np.percentile(bs,5):+.2f}~{np.percentile(bs,95):+.2f} · 승률 {np.mean(allr>0)*100:.0f}% · 연도별 {yr.to_dict('index')}")
print("### 3. 현행 H3(N20 SL2 T3, MA200순 양방향)와 합산(포지션 1개, H3 우선)")
def h3rows():
    sl = sig(120, 1, "MA200순"); ss = sig(120, -1, "MA200순")
    ev = sorted([(i, 1) for i in sl] + [(i, -1) for i in ss]); rows = []; busy = 0
    for i, sd in ev:
        if TC[i] < busy: continue
        e = sim.O[sim.idx[TC[i]]]; r = sim.run(TC[i], sd, None, e - sd*2*ATR[i], "trail", ATR[i], m=3)
        if r is None: continue
        rows.append((h4.dt[i], r[0], TC[i], r[1] if r[1] > 0 else 9e18, "H3")); busy = rows[-1][3]
    return rows
h3 = h3rows(); show("H3 단독", h3)
for N in (30, 42):
    cand = sig(N, 1, "MA200순"); ev = sorted([(i, "H3", 1) for i in sig(120,1,"MA200순")] + [(i, "H3", -1) for i in sig(120,-1,"MA200순")] + [(i, "S", 1) for i in cand], key=lambda x: (x[0], x[1] != "H3"))
    rows = []; busy = 0
    for i, src, sd in ev:
        if TC[i] < busy: continue
        e = sim.O[sim.idx[TC[i]]]; k = 2 if src == "H3" else 1.5
        r = sim.run(TC[i], sd, None, e - sd*k*ATR[i], "trail", ATR[i], m=3)
        if r is None: continue
        rows.append((h4.dt[i], r[0], TC[i], r[1] if r[1] > 0 else 9e18, src)); busy = rows[-1][3]
    a, b = show(f"H3 + 롱N{N//6}일 합산", rows)
    yrs_a = (SPLIT - START).days/365; yrs_b = (h4.dt.iloc[-1] - SPLIT).days/365
    ha = np.array([r for t,r,*_ in h3 if START <= t < SPLIT]); hb = np.array([r for t,r,*_ in h3 if t >= SPLIT])
    print(f"  └ 연간 R: H3 {ha.sum()/yrs_a:+.1f}/{hb.sum()/yrs_b:+.1f} → 합산 {a.sum()/yrs_a:+.1f}/{b.sum()/yrs_b:+.1f} · 연 건수 {len(ha)/yrs_a:.0f}/{len(hb)/yrs_b:.0f} → {len(a)/yrs_a:.0f}/{len(b)/yrs_b:.0f} · 신규 출처 {sum(1 for x in rows if x[4]=='S')}건")
print("### 4. 이번 하락·반등(11/20~12/9) 신호")
for nm, side, N, f in [("롱 N5일 없음",1,30,"없음"),("롱 N5일 MA200순",1,30,"MA200순"),("숏 N5일 MA200순",-1,30,"MA200순"),("숏 N20일 MA200순(H3)",-1,120,"MA200순")]:
    rr = [(str(t)[5:16], round(r,2), "진행" if e2 > 9e17 else "") for t,r,_,e2 in bt(sig(N, side, f), side, 1.5 if N<120 else 2, 3) if t >= pd.Timestamp("2026-11-20", tz="UTC")]
    print(f"  {nm}: {rr}")
print("데이터 끝:", h4.dt.iloc[-1])
