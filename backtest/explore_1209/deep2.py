"""12/9 2차 탐색(사전 등록): 통과 기준 = 설계·확인 모두 평균 R>0, 설계 n≥20, 이웃 변형 과반 양 구간 +, 수수료 0.05%에도 +.
기준 셋업: H3-S 롱(4H 종가 > 직전 7일 최고, 일봉 MA200 위, 다음 1H 시가, SL 1.5ATR, 트레일링 3ATR, 14일) / H3(N20, SL2, T3, MA200 순방향 양방향)."""
import sys, numpy as np, pandas as pd
sys.path.insert(0, sys.argv[3]); from lib import *
c, h4 = load(sys.argv[1], sys.argv[2])
T,O,Hh,Ll,Cc = (c[k].values for k in ["t","o","h","l","c"]); idx = {t:i for i,t in enumerate(T)}
H, L, CL, ATR, TC = h4.h.values, h4.l.values, h4.c.values, h4.atr.values, h4.tc.values
ma200, ma50 = h4.ma200.values, h4.ma50.values
sl200 = (pd.Series(ma200) - pd.Series(ma200).shift(120)).values
ema20 = pd.Series(CL).ewm(span=20, adjust=False).mean().values
atrp = ATR/CL; atr_rank = pd.Series(atrp).rolling(540, min_periods=200).rank(pct=True).values   # 90일 분위
et_hour = pd.to_datetime(TC, unit="s", utc=True).tz_convert("America/New_York").hour
sys.path.insert(0, "/home/claude/willhakor"); from monitor.flows import parse_farside
etf = pd.Series({pd.Timestamp(r["date"]): r["total"] for r in parse_farside(open(sys.argv[1]+"/farside_all.html").read())})

def run(j, side, sl, m=3.0, days=14, fee=0.0001, slip=0.001, part=None, be=None, add=None, atr=None):
    """j = 진입 1H 인덱스(시가). part=(R배, 비율) 부분 익절, be=R배 도달 시 SL 본전, add=(ATR배) 4H 종가가 진입+add×ATR이면 1단위 추가(SL 전체 본전)."""
    e = O[j]; d = (e - sl)*side
    if d <= e*0.004: return None
    cur = sl; ext = e; end = T[j] + days*86400; k = j; pnl = 0.0; q = 1.0; adds = []; did_part = False
    while k < len(T) and T[k] < end:
        hit = (Ll[k] <= cur) if side > 0 else (Hh[k] >= cur)
        if hit:
            px = cur*(1 - side*slip); pnl += q*(px-e)*side + sum((px-a)*side for a in adds); q = 0; adds = []; break
        if part and not did_part:
            tp = e + side*part[0]*d
            if (Hh[k] >= tp) if side > 0 else (Ll[k] <= tp): pnl += part[1]*(tp-e)*side; q -= part[1]; did_part = True
        if be and ((Hh[k] >= e+side*be*d) if side > 0 else (Ll[k] <= e-side*be*d)): cur = max(cur, e) if side > 0 else min(cur, e)
        if (T[k]+3600) % 14400 == 0:
            ext = max(ext, Cc[k]) if side > 0 else min(ext, Cc[k])
            cur = max(cur, ext - m*atr) if side > 0 else min(cur, ext + m*atr)
            if add and not adds and (Cc[k] - e)*side >= add*atr and k+1 < len(T):
                adds.append(O[k+1]); cur = max(cur, e) if side > 0 else min(cur, e)
        k += 1
    if q > 0 or adds:
        kk = min(k, len(T)) - 1; px = Cc[kk]; pnl += q*(px-e)*side + sum((px-a)*side for a in adds)
    n_units = 1 + len(adds)
    pnl -= fee*2*e*n_units
    return pnl/d, (T[k] if k < len(T) else 9e18)

def signals(kind, side, N=42, filt="MA200"):
    out = []
    for i in range(130, len(h4)):
        if np.isnan(ma200[i]): continue
        trend = (CL[i] > ma200[i]) if side > 0 else (CL[i] < ma200[i])
        if filt == "MA200" and not trend: continue
        if filt == "MA50·200·기울기" and not (((CL[i] > ma50[i] > ma200[i]) and sl200[i] > 0) if side > 0 else ((CL[i] < ma50[i] < ma200[i]) and sl200[i] < 0)): continue
        if filt == "MA50<200·기울기" and not ((CL[i] < ma200[i]) and ma50[i] < ma200[i] and sl200[i] < 0): continue
        if kind == "brk":
            lvl = H[i-N:i].max() if side > 0 else L[i-N:i].min()
            if (CL[i] > lvl) if side > 0 else (CL[i] < lvl): out.append(i)
        elif kind == "pull":   # 추세 중 4H EMA20 눌림: 최근 5일 안 7일 신고가(저가) + 이번 봉 꼬리가 EMA20 터치 후 종가 회복
            rec = (H[i-30:i].max() >= H[i-72:i-30].max()) if side > 0 else (L[i-30:i].min() <= L[i-72:i-30].min())
            touch = (L[i] <= ema20[i] and CL[i] > ema20[i] and CL[i-1] > ema20[i-1]) if side > 0 else (H[i] >= ema20[i] and CL[i] < ema20[i] and CL[i-1] < ema20[i-1])
            if rec and touch: out.append(i)
        elif kind == "d1":     # 일봉 종가 돌파(UTC 00시 마감 4H 봉에서만 판정)
            if pd.Timestamp(TC[i], unit="s", tz="UTC").hour != 0: continue
            lvl = H[i-6*N:i-5].max() if side > 0 else L[i-6*N:i-5].min()
            if (CL[i] > lvl) if side > 0 else (CL[i] < lvl): out.append(i)
    return out

def bt(sigs, side, k=1.5, m=3.0, fee=0.0001, hours=None, delay=False, extra=None, slmode="atr", **kw):
    rows = []; busy = 0
    for i in sigs:
        if TC[i] < busy: continue
        if extra is not None and not extra(i): continue
        t_e = TC[i]
        if hours is not None and et_hour[i] not in hours:
            if not delay: continue
            # 사용자 기상 08시 ET 첫 1H 시가로 지연 진입
            tt = pd.Timestamp(TC[i], unit="s", tz="UTC").tz_convert("America/New_York")
            nxt = (tt.normalize() + pd.Timedelta(hours=8)); nxt = nxt if nxt > tt else nxt + pd.Timedelta(days=1)
            t_e = int(nxt.tz_convert("UTC").timestamp())
        j = idx.get(t_e)
        if j is None: continue
        e = O[j]
        if slmode == "swing": sl = min(L[i-6:i+1].min() - 0.5*ATR[i], e - ATR[i]) if side > 0 else max(H[i-6:i+1].max() + 0.5*ATR[i], e + ATR[i])
        else: sl = e - side*k*ATR[i]
        r = run(j, side, sl, m=m, fee=fee, atr=ATR[i], **kw)
        if r is None: continue
        rows.append((h4.dt[i], r[0])); busy = r[1]
    return rows
RES = []
def rep(fam, name, rows, fee_rows=None):
    a = np.array([r for t,r in rows if START <= t < SPLIT]); b = np.array([r for t,r in rows if t >= SPLIT])
    fa = ""
    if fee_rows is not None:
        x = np.array([r for t,r in fee_rows if t >= START]); fa = f" | 0.05% {x.mean():+.2f}"
    yrs_a, yrs_b = (SPLIT-START).days/365, (h4.dt.iloc[-1]-SPLIT).days/365
    RES.append(dict(fam=fam, name=name, na=len(a), ra=a.mean() if len(a) else np.nan, nb=len(b), rb=b.mean() if len(b) else np.nan, ya=a.sum()/yrs_a, yb=b.sum()/yrs_b))
    print(f"[{fam}] {name:40s} 설계 {fmt(a)} (연 {a.sum()/yrs_a:+.1f}R) | 확인 {fmt(b)} (연 {b.sum()/yrs_b:+.1f}R){fa}")
    return rows

L7 = signals("brk", 1, 42); 
print("## E. 출구 (H3-S 롱 기준)")
for m in (2.5, 3, 4, 5): rep("E출구", f"트레일링 {m}ATR", bt(L7, 1, m=m))
for p in ((1.5, 0.3), (2, 0.3), (2, 0.5), (3, 0.3)): rep("E출구", f"부분 익절 {p[0]}R {int(p[1]*100)}% + T3", bt(L7, 1, part=p))
for b_ in (1.0, 1.5): rep("E출구", f"{b_}R 도달 시 본전 + T3", bt(L7, 1, be=b_))
for dd in (7, 21, 30): rep("E출구", f"최장 {dd}일 + T3", bt(L7, 1, days=dd))
rep("E출구", "SL 스윙 저점 기준 + T3", bt(L7, 1, slmode="swing"))
print("## E'. H3 출구(N20 롱·숏, SL2)")
for sd in (1, -1):
    s20 = signals("brk", sd, 120)
    for m in (3, 4): rep("E'H3", f"H3 {'롱' if sd>0 else '숏'} T{m}", bt(s20, sd, k=2, m=m))
    rep("E'H3", f"H3 {'롱' if sd>0 else '숏'} 부분 2R 30% + T4", bt(s20, sd, k=2, m=4, part=(2, 0.3)))
print("## S. 하락장 숏 국면 필터 (N7 돌파 숏)")
for f in ("MA200", "MA50<200·기울기", "MA50·200·기울기"):
    for m in (3, 4): rep("S숏", f"{f} T{m}", bt(signals("brk", -1, 42, f), -1, m=m), bt(signals("brk", -1, 42, f), -1, m=m, fee=0.0005))
for N in (18, 30, 60): rep("S숏", f"MA50<200·기울기 N{N//6}일 T3", bt(signals("brk", -1, N, "MA50<200·기울기"), -1))
print("## P. 추세 중 4H EMA20 눌림")
for sd in (1, -1):
    for f in ("MA200", "MA50·200·기울기"):
        for m in (3, 4): rep("P눌림", f"{'롱' if sd>0 else '숏'} {f} T{m}", bt(signals("pull", sd, 42, f), sd, m=m, slmode="swing"))
print("## X. 실행 가능 시간(ET 03시 종가는 사용자 수면)")
awake = {7, 11, 15, 19, 23}
rep("X시간", "H3-S 롱 전체(기준)", bt(L7, 1))
rep("X시간", "H3-S 롱 03시 종가 건너뜀", bt(L7, 1, hours=awake))
rep("X시간", "H3-S 롱 03시 종가 → 08시 진입", bt(L7, 1, hours=awake, delay=True))
for sd in (1, -1): rep("X시간", f"H3 {'롱' if sd>0 else '숏'} 03시 → 08시 진입", bt(signals("brk", sd, 120), sd, k=2, hours=awake, delay=True))
print("## V. 변동성·ETF 필터 (H3-S 롱)")
rep("V필터", "ATR% 90일 하위 1/3", bt(L7, 1, extra=lambda i: atr_rank[i] <= 1/3))
rep("V필터", "ATR% 90일 중간 1/3", bt(L7, 1, extra=lambda i: 1/3 < atr_rank[i] <= 2/3))
rep("V필터", "ATR% 90일 상위 1/3", bt(L7, 1, extra=lambda i: atr_rank[i] > 2/3))
def etf_prev(i):
    d = pd.Timestamp(TC[i], unit="s", tz="UTC").tz_convert("America/New_York").normalize().tz_localize(None)
    s = etf[etf.index < d]; return s.iloc[-1] if len(s) and (d - s.index[-1]).days <= 4 else np.nan
rep("V필터", "ETF 직전 거래일 유입(>0)", bt(L7, 1, extra=lambda i: etf_prev(i) > 0))
rep("V필터", "ETF 직전 거래일 유출(<0)", bt(L7, 1, extra=lambda i: etf_prev(i) < 0))
print("## D. 일봉 종가 돌파")
for sd in (1, -1):
    for N in (7, 10, 20): rep("D일봉", f"{'롱' if sd>0 else '숏'} 일봉 {N}일 돌파 SL2 T3", bt(signals("d1", sd, N), sd, k=2))
print("## A. 추가 진입(불타기): 4H 종가가 진입 + x ATR이면 1단위 추가·SL 본전")
for x in (1.5, 2.0, 3.0): rep("A추가", f"H3-S 롱 +{x}ATR 추가", bt(L7, 1, add=x))
for sd in (1, -1): rep("A추가", f"H3 {'롱' if sd>0 else '숏'} +2ATR 추가", bt(signals("brk", sd, 120), sd, k=2, add=2.0))
import pickle; pickle.dump(RES, open(sys.argv[4], "wb"))
