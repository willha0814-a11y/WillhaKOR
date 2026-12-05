import sys,pickle,math,numpy as np,pandas as pd
sys.path.insert(0,"backtest")
from engine import *
b4,h1,_=pickle.load(open("backtest/out/base.pkl","rb"))
s,q=pickle.load(open("backtest/out/s.pkl","rb"))
from datetime import datetime,timezone
ts=lambda y,m,d:int(datetime(y,m,d,tzinfo=timezone.utc).timestamp())
D0,D1=ts(2023,7,1),ts(2025,7,1)
H,L,C,T,A=b4.h.values,b4.l.values,b4.c.values,b4.t.values,b4.atr.values
rows=[]
for i in range(200,len(b4)):
    a=A[i]
    if math.isnan(a) or math.isnan(b4.ma200.iat[i]): continue
    for sg in (1,-1):
        # 직전 30봉(5일) 저점/고점 스윕 후 같은 봉 종가 회복 (H1과 같은 정의, 4H 확정)
        ref = L[i-30:i].min() if sg==1 else H[i-30:i].max()
        swept = (L[i]<ref and C[i]>ref) if sg==1 else (H[i]>ref and C[i]<ref)
        if not swept: continue
        E=C[i]; ext=L[i] if sg==1 else H[i]
        SL=ext-sg*0.5*a; d=max(abs(E-SL),a,E*0.01); SL=E-sg*d
        # TP: 30일 클러스터 구조
        tp=fractal_points(H[i-179:i+1],L[i-179:i+1],T[i-179:i+1])
        cl=clusters([(k,v,t,j) for k,v,t,j in tp],0.3*a)
        tg=sorted({round(x["lo"] if sg==1 else x["hi"]) for x in cl if (x["lo"]>E if sg==1 else x["hi"]<E)},reverse=(sg==-1))
        tp1=next((x for x in tg if abs(x-E)>=max(1.5*a,E*.02)),None)
        if tp1 is None: continue
        tp2=next((x for x in tg if abs(x-E)>=abs(tp1-E)+a),None)
        if tp2 is None:
            base=tp1+sg*a; tp2=math.ceil(base/1000)*1000 if sg==1 else math.floor(base/1000)*1000
        sp=abs(E-SL)/E
        Rf=lambda tp:(abs(tp-E)/E-2*FEE)/(sp+2*FEE+SLIP)
        rows.append(dict(i=i,t=int(T[i]+H4),side="long" if sg==1 else "short",E=E,SL=SL,TP1=tp1,TP2=tp2,atr=a,P=E,wrr=.3*Rf(tp1)+.7*Rf(tp2),
                         fund=b4.fund.iat[i],counter=(E<b4.ma50.iat[i] and E<b4.ma200.iat[i]) if sg==1 else (E>b4.ma50.iat[i] and E>b4.ma200.iat[i]),rsi=b4.rsi.iat[i]))
c=pd.DataFrame(rows); c=dedupe(c,24,1.0)
# 즉시 체결(4H 종가 시장가): 진입가를 다음 1H 봉에서 반드시 체결되게 valid_h=1, 롱은 E를 다음봉 저가 이상으로 간주
p=Params(); p.valid_h=1
c2=c.copy()
t1=h1.t.values; 
for k,r in c2.iterrows():
    j=np.searchsorted(t1,r.t)
    if j<len(t1):
        c2.at[k,"E"]=h1.o.values[j]
r=simulate(c2.reset_index(drop=True),h1,b4,p)
r=r[r.filled]
r["per"]=np.where(r.t<D0,"warm",np.where(r.t<D1,"설계","확인")); r=r[r.per!="warm"]
r["fz"]=np.where((r.side=="long")&(r.fund<=q["p5"]),"롱·펀딩≤p5",np.where((r.side=="short")&(r.fund>=q["p95"]),"숏·펀딩≥p95","기타"))
pd.set_option("display.float_format",lambda v:f"{v:.2f}")
def boot(x):
    x=np.asarray(x); rng=np.random.default_rng(0)
    if len(x)<5: return "-"
    m=[rng.choice(x,len(x)).mean() for _ in range(2000)]; return f"{np.percentile(m,5):+.2f}~{np.percentile(m,95):+.2f}"
g=r.groupby(["side","fz","per"]).agg(n=("R","size"),TP1률=("tp1","mean"),R=("R","mean"),CI=("R",boot),가중RR=("wrr","mean"))
print(g)
print(r.groupby(["side","counter","per"]).agg(n=("R","size"),R=("R","mean")).unstack())
print(r.groupby("per").agg(n=("R","size"),TP1률=("tp1","mean"),R=("R","mean"),CI=("R",boot)))
pickle.dump(r,open("backtest/out/trap.pkl","wb"))
