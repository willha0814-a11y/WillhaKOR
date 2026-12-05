import pickle, numpy as np, pandas as pd
from datetime import datetime, timezone
b4,h1,s = pickle.load(open("backtest/out/base.pkl","rb"))
ts=lambda y,m,d:int(datetime(y,m,d,tzinfo=timezone.utc).timestamp())
D0,D1,T1=ts(2023,7,1),ts(2025,7,1),ts(2026,12,6)
s["per"]=np.where(s.t<D0,"warm",np.where(s.t<D1,"설계","확인"))
s=s[s.per!="warm"]
f=pd.read_csv("backtest/data/deribit_funding_1h.csv"); f["fund"]=f.interest_8h*100
fd=f[(f.t>=D0)&(f.t<D1)].fund
q={k:fd.quantile(v) for k,v in dict(p1=.01,p5=.05,p95=.95,p99=.99).items()}
print("design funding q",{k:round(v,4) for k,v in q.items()})
s["posn"]=np.where(((s.side=="long")&(s.fund<=q["p5"]))|((s.side=="short")&(s.fund>=q["p95"])),"우호",
          np.where(((s.side=="long")&(s.fund>=q["p95"]))|((s.side=="short")&(s.fund<=q["p5"])),"역풍","중립"))
def boot(x,n=2000):
    x=np.asarray(x); 
    if len(x)<5: return (np.nan,np.nan)
    rng=np.random.default_rng(0); m=[rng.choice(x,len(x)).mean() for _ in range(n)]
    return np.percentile(m,5),np.percentile(m,95)
def st(g):
    fl=g[g.filled]
    lo,hi=boot(fl.R)
    return pd.Series(dict(후보=len(g),체결=len(fl),체결률=len(fl)/max(len(g),1),TP1률=fl.tp1.mean() if len(fl) else np.nan,
        SL률=(fl.outcome=="SL").mean() if len(fl) else np.nan,평균R=fl.R.mean(),CI5=lo,CI95=hi,가중RR=g.wrr.mean()))
pd.set_option("display.width",200); pd.set_option("display.max_columns",20); pd.set_option("display.float_format",lambda v:f"{v:.2f}")
print("\n[1] 전체 필터 통과 (실전 규칙)"); print(s[s.passed].groupby("per").apply(st))
print("\n[1b] 통과, 방향별"); print(s[s.passed].groupby(["per","side"]).apply(st))
print("\n[2] 필터 하나만 걸린 후보(섀도) 결과"); one=s[s.fails.str.count(",")==0]
one=one[one.fails!=""]; print(one.groupby(["fails","per"]).apply(st))
print("\n[3] 모든 후보(필터 무시)"); print(s[s.fails.str.contains("TP구조")==False].groupby("per").apply(st))
print("\n[4] 통과 후보 그룹(방향×근거×포지셔닝)"); s["ng"]=np.where(s.nconf>=3,"3+","2")
print(s[s.passed].groupby(["side","ng","posn","per"]).apply(st)[["후보","체결","TP1률","평균R","CI5","CI95"]])
pickle.dump((s,q),open("backtest/out/s.pkl","wb"))
