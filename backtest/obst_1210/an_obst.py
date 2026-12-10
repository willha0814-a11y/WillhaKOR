import pickle, numpy as np, pandas as pd
from datetime import datetime, timezone
b4, s, s5 = pickle.load(open("/tmp/bt/work/obst.pkl","rb"))
ts=lambda y,m,d:int(datetime(y,m,d,tzinfo=timezone.utc).timestamp())
D0,D1=ts(2023,7,1),ts(2025,7,1)
for x in (s,s5):
    x["per"]=np.where(x.t<D0,"warm",np.where(x.t<D1,"설계","확인"))
yrs={"설계":2.0,"확인":(s.t.max()-D1)/86400/365}
def boot(x,n=3000):
    x=np.asarray(x)
    if len(x)<5: return (np.nan,np.nan)
    rng=np.random.default_rng(0); m=rng.choice(x,(n,len(x))).mean(1); return np.percentile(m,5),np.percentile(m,95)
def st(g, label):
    rows=[]
    for per in ("설계","확인"):
        fl=g[(g.per==per)&g.filled]
        lo,hi=boot(fl.R)
        rows.append(f"{per} n{len(fl):3d}(연{len(fl)/yrs[per]:4.1f}) R{fl.R.mean():+.2f} [{lo:+.2f},{hi:+.2f}] TP1 {fl.tp1.mean()*100:3.0f}%")
    print(f"{label:28s} | "+" | ".join(rows))
base=s[s.base_ok]; base5=s5[s5.base_ok]
q=base.sc1[base.d1<=1.5].quantile([.33,.67]); print("강도 근사 분위", q.round(1).to_dict())
strong=q.iloc[1]
def anyobs(r, rad, minsc=0): return any(d<=rad and sc>=minsc for d,t,sc,px in r)
st(base[base.obs.apply(lambda o: not anyobs(o,1.5))], "V0 현행 1.5ATR 제외")
st(base[base.obs.apply(lambda o: not anyobs(o,1.0))], "V1 1.0ATR")
st(base[base.obs.apply(lambda o: not anyobs(o,0.75))], "V2 0.75ATR")
st(base, "V3 장애물 필터 없음")
st(base[~(base.d1 < base.sl_atr)], "V4 1R(손절폭) 안만 제외")
st(base[base.obs.apply(lambda o: not anyobs(o,1.5,strong))], "V6 강(상위1/3)만 제외")
ok5=base5[~((base5.d1<=1.5)&((base5.d1-0.2)<base5.sl_atr))]
st(ok5, "V5 TP1을 장애물 앞(≥1R)")
print("\n-- 장애물로만 탈락한 후보(현행 기준) --")
only=base[base.obs.apply(lambda o: anyobs(o,1.5))]
st(only, "탈락분 전체")
st(only[only.sc1>=strong], "탈락분 중 첫 장애물 강")
st(only[only.sc1<strong], "탈락분 중 첫 장애물 중·약")
for a,b_ in ((0,0.5),(0.5,1.0),(1.0,1.5)):
    st(only[(only.d1>a)&(only.d1<=b_)], f"첫 장애물 거리 {a}~{b_}ATR")
print("\n-- 방향별 V0 vs V3 --")
for sd in ("long","short"):
    st(base[(base.side==sd)&base.obs.apply(lambda o: not anyobs(o,1.5))], f"{sd} V0")
    st(base[(base.side==sd)], f"{sd} V3")
print("\n-- 장애물 존재 빈도: 후보 중 1.5ATR 안 장애물 비율 --")
for per in ("설계","확인"):
    g=base[base.per==per]; print(per, f"{(g.d1<=1.5).mean()*100:.0f}%", "· 1.0ATR", f"{(g.d1<=1.0).mean()*100:.0f}%", "· 손절폭 안", f"{(g.d1<g.sl_atr).mean()*100:.0f}%")
g=base[base.t>ts(2026,11,1)]; print("최근 2026-11~", f"{(g.d1<=1.5).mean()*100:.0f}% n{len(g)}")
