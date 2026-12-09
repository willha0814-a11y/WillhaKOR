import sys, numpy as np, pandas as pd
exec(open(sys.argv[3] + "/deep2.py").read().split("RES = []")[0])   # 함수·데이터 재사용
def stats(rows, tag, unit_usd=(14.3, 7.2)):
    r = np.array([x for t,x in rows if t >= START]); ts = [t for t,x in rows if t >= START]
    a = np.array([x for t,x in rows if START <= t < SPLIT]); b = np.array([x for t,x in rows if t >= SPLIT])
    eq = np.cumsum(r); dd = (eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min()
    ls = mx = 0
    for x in r: ls = ls + 1 if x < 0 else 0; mx = max(mx, ls)
    yrs = (h4.dt.iloc[-1] - START).days/365
    print(f"{tag:34s} 설계 {fmt(a)} | 확인 {fmt(b)} | 연 {len(r)/yrs:.0f}건 {r.sum()/yrs:+.1f}R(${r.sum()/yrs*unit_usd[0]:+.0f} @0.5%) | 최대낙폭 {dd:.1f}R | 최장 {mx}연패")
awake = {7, 8, 11, 12, 15, 16, 19, 20, 23}
L7 = signals("brk", 1, 42)
print("## 실행 가능 시간 보정(EST/EDT): 잠든 시간 종가 → 08시 ET 진입")
for tag, kw in [("H3-S 롱 기준", {}), ("H3-S 롱 08시 지연", dict(hours=awake, delay=True)), ("H3-S 롱 잠든 시간 건너뜀", dict(hours=awake))]:
    stats(bt(L7, 1, **kw), tag)
print("## 수수료 0.05% 점검")
stats(bt(L7, 1, fee=0.0005, hours=awake, delay=True), "H3-S 롱 08시 지연 · 0.05%")
stats(bt(L7, 1, add=1.5, fee=0.0005, hours=awake, delay=True), "H3-S 롱 +1.5ATR 추가 · 0.05%")
for N in (7, 10, 20): stats(bt(signals("d1", 1, N), 1, k=2, fee=0.0005), f"일봉 {N}일 돌파 롱 · 0.05%")
print("## 추가 진입 이웃 변형(롱 N5·10일)")
for N in (30, 60):
    for x in (1.5, 2.0): stats(bt(signals("brk", 1, N), 1, add=x, hours=awake, delay=True), f"롱 N{N//6}일 +{x}ATR 추가")
for N in (7, 10, 20): stats(bt(signals("d1", 1, N), 1, k=2, add=1.5), f"일봉 {N}일 롱 +1.5ATR 추가")
print("## 포트폴리오(포지션 1개, 우선순위 H3 > H3-S > 일봉) · 1R = 0.5% × $2,867 ≈ $14")
def combo(srcs):
    ev = []
    for pri, (name, sigs, sd, kw) in enumerate(srcs): ev += [(i, pri, name, sd, kw) for i in sigs]
    ev.sort(key=lambda x: (x[0], x[1])); rows = []; busy = 0; cnt = {}
    for i, pri, name, sd, kw in ev:
        if TC[i] < busy: continue
        rr = bt([i], sd, **kw)
        if not rr: continue
        j = idx.get(TC[i]); r = run(j, sd, O[j] - sd*kw.get("k", 1.5)*ATR[i], atr=ATR[i], **{k: v for k, v in kw.items() if k in ("m", "add", "fee")})
        rows.append(rr[0]); busy = r[1] if r else busy; cnt[name] = cnt.get(name, 0) + 1
    return rows, cnt
H3L, H3S = signals("brk", 1, 120), signals("brk", -1, 120); D10 = signals("d1", 1, 10)
base = [("H3롱", H3L, 1, dict(k=2)), ("H3숏", H3S, -1, dict(k=2))]
for tag, srcs in [("① 현행 H3", base),
                  ("② H3 + H3-S 롱", base + [("H3-S", L7, 1, dict(hours=awake, delay=True))]),
                  ("③ ② + 추가 진입(H3-S)", base + [("H3-S", L7, 1, dict(hours=awake, delay=True, add=1.5))]),
                  ("④ ③ + 일봉 10일 롱", base + [("H3-S", L7, 1, dict(hours=awake, delay=True, add=1.5)), ("D10", D10, 1, dict(k=2))])]:
    rows, cnt = combo(srcs); stats(rows, tag); print("   출처:", cnt)
