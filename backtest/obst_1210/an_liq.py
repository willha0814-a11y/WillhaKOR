import pickle, json, numpy as np, pandas as pd
from datetime import datetime, timezone
b4, s, s5 = pickle.load(open("/tmp/bt/work/obst.pkl","rb"))
ts=lambda y,m,d:int(datetime(y,m,d,tzinfo=timezone.utc).timestamp())
D0,D1=ts(2023,7,1),ts(2025,7,1)
s["per"]=np.where(s.t<D0,"warm",np.where(s.t<D1,"설계","확인"))
# 펀딩 분위(설계 구간 기준)
f=pd.read_csv("/tmp/bt/bt/backtest/data/deribit_funding_1h.csv"); f["fund"]=f.interest_8h*100
fd=f[(f.t>=D0)&(f.t<D1)].fund; p5,p50,p95=fd.quantile([.05,.5,.95])
# 거래소 순유입 z30
cm=pd.DataFrame(json.load(open("/tmp/bt/bt/backtest/data/cm_hist.json"))["data"])
cm["net"]=cm.FlowInExNtv.astype(float)-cm.FlowOutExNtv.astype(float)
cm["t"]=pd.to_datetime(cm.time).astype("int64")//10**9+86400   # 다음 날부터 사용 가능
mu=cm.net.shift(1).rolling(30).mean(); sd=cm.net.shift(1).rolling(30).std()
cm["z"]=(cm.net-mu)/sd
print("cm 범위", datetime.utcfromtimestamp(cm.t.min()).date(), datetime.utcfromtimestamp(cm.t.max()).date())
s=pd.merge_asof(s.sort_values("t"), cm[["t","z"]].sort_values("t"), on="t", direction="backward")
# 4H 거래량 배수·직전 24h 가격 변화
b4["vx"]=b4.v/b4.v.rolling(120).median(); b4["chg24"]=b4.c.pct_change(6)*100
b4["ct"]=b4.t+4*3600
s=pd.merge_asof(s.sort_values("t"), b4[["ct","vx","chg24"]].sort_values("ct"), left_on="t", right_on="ct", direction="backward")
s=s[(s.per!="warm")&s.filled]
def boot(x,n=3000):
    x=np.asarray(x)
    if len(x)<5: return (np.nan,np.nan)
    rng=np.random.default_rng(0); m=rng.choice(x,(n,len(x))).mean(1); return np.percentile(m,5),np.percentile(m,95)
def row(g,label):
    out=[]
    for per in ("설계","확인"):
        x=g[g.per==per].R; lo,hi=boot(x)
        out.append(f"{per} n{len(x):3d} {x.mean():+.2f} [{lo:+.2f},{hi:+.2f}]")
    print(f"{label:34s} | "+" | ".join(out))
base=s[s.base_ok]
for sd_ in ("short","long"):
    g=base[base.side==sd_]; nm="저항 숏" if sd_=="short" else "지지 롱"
    print(f"\n== {nm} (장애물 필터 없이, 추세·위치·근거 통과) ==")
    row(g,"전체")
    row(g[g.fund<=p5],"펀딩 ≤p5 (숏 쏠림)")
    row(g[(g.fund>p5)&(g.fund<p95)],"펀딩 p5~p95")
    row(g[g.fund>=p95],"펀딩 ≥p95 (롱 쏠림)")
    row(g[g.chg24>0],"진입 전 24h 가격↑")
    row(g[g.chg24<=0],"진입 전 24h 가격↓")
    row(g[g.vx>=1.5],"4H 거래량 ≥1.5배")
    row(g[g.vx<1.0],"4H 거래량 <1배")
    row(g[g.z>=1],"거래소 순유입 z≥+1(매도 압력)")
    row(g[g.z<=-1],"거래소 순유입 z≤−1(유출)")
    row(g[(g.z>-1)&(g.z<1)],"거래소 z 중립")
print("\n== 저항 숏 · 거래량 기준 민감도 / 장애물 결합 ==")
g=base[base.side=="short"]
for th in (1.0,1.2,1.5,2.0): row(g[g.vx>=th], f"거래량 ≥{th}배")
row(g[(g.vx>=1.5)&~(g.d1<=1.5)], "거래량≥1.5 & 장애물 없음(현행)")
row(g[(g.vx>=1.5)&(g.d1<=1.5)], "거래량≥1.5 & 장애물 있음")
row(g[(g.vx<1.5)&~(g.d1<=1.5)], "거래량<1.5 & 장애물 없음")
row(g[(g.vx<1.5)&(g.d1<=1.5)], "거래량<1.5 & 장애물 있음")
row(g[(g.vx>=1.5)&(g.fund<=p50)], "거래량≥1.5 & 펀딩≤p50")
row(g[(g.vx>=1.5)&(g.fund>p50)], "거래량≥1.5 & 펀딩>p50")
