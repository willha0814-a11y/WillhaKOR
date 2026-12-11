"""P3 H3 불타기(사전 정한 규칙). H3 보유 중 같은 방향 새 H3 신호(4H 종가가 20일 최고/최저 갱신)가 나오면
조건 충족 시 1단위 추가(추가분 손절폭 2×ATR). 로빈후드 SL 1개 → 전체 SL = max(기존 트레일, 추가 진입 − 2ATR) (숏 반대).
조건: 'be' = 기존 트레일 SL이 원 진입가 이상(원 포지션 위험 0, 총위험 한도 2% 유지) / X R 이익 이상.
통과: 설계·확인 모두 연 증분>0, 추가분 평균 R>0, 이웃 과반, 수수료 0.05%에서도 증분>0"""
import sys; sys.path.insert(0, "/home/claude/bt/backtest/explore_1211")
import core
from core import *
def run(fee, cond, K, unify=True):
    core.FEE = fee
    c = load(); c, b4 = build(c); sim = Sim(c, b4)
    T,O,H,L,C = sim.T,sim.O,sim.H,sim.L,sim.C; TC,ATR,Cc = b4.tc.values,b4.atr.values,b4.c.values
    sig = []
    for sd in (1,-1):
        for i in brk_signals(b4,120,sd):
            if ma_ok(b4,i,sd) and int(TC[i]) in sim.idx: sig.append((sim.idx[int(TC[i])], sd, ATR[i]))
    sig.sort(); out=[]; busy=-1
    for si,(j,sd,a0) in enumerate(sig):
        if T[j] < busy: continue
        e=O[j]; d=2*a0
        if d/e>0.12: continue
        cur=e-sd*d; ext=None; end=T[j]+14*86400; adds=[]; pend=[s for s in sig[si+1:] if s[1]==sd]; k=j; px=None
        while k < len(T):
            if T[k]>=end: px=O[k]; break
            while pend and pend[0][0] <= k:
                pj,_,pa = pend.pop(0)
                if pj==k and len(adds)<K:
                    ok = ((cur-e)*sd >= 0) if cond=="be" else ((O[k]-e)*sd/d >= cond)
                    da=2*pa
                    if ok and da/O[k] <= 0.12:
                        adds.append((O[k],da))
                        if unify:
                            nsl=O[k]-sd*da; cur = max(cur,nsl) if sd>0 else min(cur,nsl)
            if (L[k]<=cur) if sd>0 else (H[k]>=cur):
                px=(min(O[k],cur) if sd>0 else max(O[k],cur))*(1-sd*SLIP); break
            tc=T[k]+3600
            if tc%H4==0 and tc in sim.atr_at_close:
                ext = C[k] if ext is None else (max(ext,C[k]) if sd>0 else min(ext,C[k]))
                nsl=ext-sd*3*sim.atr_at_close[tc]; cur=max(cur,nsl) if sd>0 else min(cur,nsl)
            k+=1
        if px is None: continue
        Rb=((px-e)*sd-core.FEE*(e+px))/d; Ra=[((px-ae)*sd-core.FEE*(ae+px))/ad for ae,ad in adds]
        out.append(dict(sig_t=int(T[j]),Rb=Rb,Ra=Ra)); busy=T[k]
    END=int(T[-1]); res=[]
    for lab,a,b in [("설계",DES0,DES1),("확인",DES1,10**12)]:
        sub=[t for t in out if a<=t["sig_t"]<b]; yrs=(min(b,END)-a)/86400/365.25
        adds=[r for t in sub for r in t["Ra"]]
        res.append(f"{lab} 증분 {sum(adds)/yrs:+5.1f}R/년 추가 n{len(adds):3d} 평균 {np.mean(adds) if adds else 0:+.2f}R · 기본 {sum(t['Rb'] for t in sub)/yrs:+5.1f}R/년")
    return " | ".join(res)
for fee in (0.0001, 0.0005):
    print(f"#### 수수료 {fee*100:.2f}%/측")
    for cond in ("be", 0.0, 0.5, 1.0):
        for K in (1,2):
            print(f"cond={cond!s:4} K={K} | {run(fee,cond,K)}")
    print(f"참고 이상적(SL 따로) be K=1 | {run(fee,'be',1,False)}")
