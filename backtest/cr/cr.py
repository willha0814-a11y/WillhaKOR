"""투매 반전 롱(CR) 백테스트 — 사전 등록(12/9):
신호(4H 종가, UTC 4h 격자): ① 직전 마감 일봉 RSI14 ≤ R ② 최근 24h Deribit 펀딩(%/8h) 최저 ≤ F
③ 베어트랩: 최근 3개 4H 봉 안에서 저가가 직전 L일 최저가를 깨고(스윕), 현재 4H 종가가 그 이전 최저가 위로 회복.
진입: 다음 1H 시가. SL = 스윕 저점 − 0.5ATR(최소 1ATR·1%). 출구 A(표준): TP1 = +1.5×SL거리 30%, 이후 SL 진입+1%, TP2 = +3×SL거리 70%, 14일.
출구 B(트레일링): SL 동일, 4H 마감마다 최고 종가 − 3ATR, 14일. 비용: 수수료 0.01%/회, SL 슬리피지 0.1%. 포지션 1개.
통과 기준(사전): 설계(2023-01~2025-06)·확인(2025-07~) 모두 평균 R>0, 설계 n≥10, 변형 과반 +, 수수료 0.05%에도 +.
"""
import sys, itertools, numpy as np, pandas as pd
D = sys.argv[1]
c = pd.read_csv(f"{D}/coinbase_1h.csv").sort_values("t").drop_duplicates("t"); c = c[c.v > 0].reset_index(drop=True)
f = pd.read_csv(f"{D}/deribit_funding_1h.csv").sort_values("t"); f["fund"] = f.interest_8h * 100
c = c.merge(f[["t","fund"]], on="t", how="left"); c["fund"] = c.fund.ffill()
c["dt"] = pd.to_datetime(c.t, unit="s", utc=True)
h4 = c.set_index("dt").resample("4h").agg({"t":"first","o":"first","h":"max","l":"min","c":"last","fund":"min"}).dropna().reset_index()
h4["tc"] = h4.t + 4*3600  # close time
pc = h4.c.shift(); tr = np.maximum(h4.h-h4.l, np.maximum((h4.h-pc).abs(), (h4.l-pc).abs()))
h4["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
h4["f24"] = h4.fund.rolling(6).min()
d1 = c.set_index("dt").c.resample("1D").last().dropna()
dd = d1.diff(); up = dd.clip(lower=0).ewm(alpha=1/14, adjust=False).mean(); dn = (-dd.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
rsi = (100 - 100/(1+up/dn)); rsi.index = rsi.index + pd.Timedelta(days=1)  # 마감 후 사용
h4["rsi_d"] = rsi.reindex(h4.dt, method="ffill").values
T = c.t.values; O = c.o.values; H = c.h.values; L = c.l.values; C = c.c.values
idx = {t:i for i,t in enumerate(T)}

def sim(i4, sl, mode, fee):
    t0 = h4.tc[i4]; j = idx.get(t0)
    if j is None: return None
    e = O[j]; slp = 0.001
    if sl >= e*0.99: sl = e*0.99
    d = e - sl; R1 = d
    end = t0 + 14*86400; tp1 = e+1.5*d; tp2 = e+3*d; got1 = False; cur = sl; hi_c = e; atr = h4.atr[i4]
    k = j; parts = []
    while k < len(T) and T[k] < end:
        if L[k] <= cur:
            px = cur*(1-slp); rem = 0.7 if got1 else 1.0; parts.append(rem*(px-e)); break
        if mode == "A":
            if not got1 and H[k] >= tp1: got1 = True; parts.append(0.3*(tp1-e)); cur = max(cur, e*1.01)
            if got1 and H[k] >= tp2: parts.append(0.7*(tp2-e)); break
        else:
            if (T[k]+3600) % (4*3600) == 0:
                hi_c = max(hi_c, C[k]); cur = max(cur, hi_c-3*atr)
        k += 1
    else:
        rem = 0.7 if got1 else 1.0; parts.append(rem*(C[min(k,len(C)-1)]-e))
    pnl = sum(parts) - fee*2*e
    return pnl/R1, T[min(k,len(T)-1)]

def run(R, F, Ld, mode="A", fee=0.0001):
    lb = Ld*6; out = []; busy = 0
    for i in range(lb+3, len(h4)):
        if h4.tc[i] < busy: continue
        if not (h4.rsi_d[i] <= R): continue
        if F is not None and not (h4.f24[i] <= F): continue
        prior = h4.l[i-lb-3:i-2].min()
        sw = h4.l[i-2:i+1].min()
        if not (sw < prior and h4.c[i] > prior): continue
        sl = min(sw - 0.5*h4.atr[i], h4.c[i]-h4.atr[i])
        r = sim(i, sl, mode, fee)
        if r is None: continue
        out.append((h4.dt[i], r[0])); busy = r[1]
    return out

def summ(out):
    a = [r for t,r in out if t < pd.Timestamp("2025-07-01", tz="UTC")]
    b = [r for t,r in out if t >= pd.Timestamp("2025-07-01", tz="UTC")]
    f = lambda x: f"n{len(x)} {np.mean(x):+.2f}R 승{np.mean([v>0 for v in x])*100:.0f}%" if x else "n0"
    return f(a), f(b), a, b
print("기간", h4.dt.iloc[0].date(), "~", h4.dt.iloc[-1].date())
res = []
for R, F, Ld, mode in itertools.product([15,20,25,30], [-0.0093,-0.0023,None], [5,10,20], ["A","B"]):
    out = run(R,F,Ld,mode); s = summ(out)
    res.append((R,F,Ld,mode,s[0],s[1],s[2],s[3]))
    print(f"RSI≤{R} 펀딩≤{F} 스윕{Ld}일 출구{mode}: 설계 {s[0]} | 확인 {s[1]}")
pos = sum(1 for r in res if r[6] and r[7] and np.mean(r[6])>0 and np.mean(r[7])>0)
print("양 구간 + 변형:", pos, "/", len(res), "· 양 구간 표본 있는 변형:", sum(1 for r in res if r[6] and r[7]))
print("--- 기본안(RSI≤15·펀딩≤p1·스윕5일·A) 건별")
for t,r in run(15,-0.0093,5,"A"): print(t, f"{r:+.2f}")
print("--- 완화안(RSI≤25·펀딩≤p5·스윕5일·A) 건별")
for t,r in run(25,-0.0023,5,"A"): print(t, f"{r:+.2f}")
print("--- 수수료 0.05%: RSI≤25·p5·5일 A", summ(run(25,-0.0023,5,"A",0.0005))[:2])
# 대조군: 같은 RSI·펀딩 조건, 트랩 없이 (4H 종가마다)
def ctrl(R,F):
    out=[];busy=0
    for i in range(130,len(h4)):
        if h4.tc[i]<busy or not(h4.rsi_d[i]<=R) or (F is not None and not h4.f24[i]<=F): continue
        r=sim(i,h4.c[i]-1.5*h4.atr[i],"A",0.0001)
        if r: out.append((h4.dt[i],r[0])); busy=r[1]
    return out
print("--- 대조군(트랩 없음, SL 1.5ATR) RSI≤25·p5:", summ(ctrl(25,-0.0023))[:2], "· RSI≤30·없음:", summ(ctrl(30,None))[:2])
