import sys; sys.path.insert(0,"/home/claude/scripts"); sys.path.insert(0,"/home/claude/bt/backtest/explore_1211")
from h3pyr_lib import *
import core
for K,lab in ((0,"현행 A"),(1,"A+불타기 be K1"),(2,"A+불타기 be K2")):
    out,sim,c,b4 = run(0.0001,"be",K,raw=True)
    s4=gen_trades(sim,c,b4,"S4")
    h=[dict(strat="H3",sig_t=t["sig_t"],entry_t=t["entry_t"],exit_t=t["exit_t"],open=False,R=t["Rb"]+sum(t["Ra"]),side=t["side"]) for t in out]
    P=one_pos(h+s4,{"H3":0,"S4":1}); END=int(sim.T[-1])
    row=[]
    for nm,a,b in [("설계",DES0,DES1),("확인",DES1,10**12)]:
        sub=sorted([t for t in P if a<=t["sig_t"]<b],key=lambda t:t["exit_t"]); x=np.array([t["R"]*(2 if t["strat"]=="H3" else 1) for t in sub])
        yrs=(min(b,END)-a)/86400/365.25; cum=np.cumsum(x); dd=(cum-np.maximum.accumulate(np.r_[0,cum])[1:]).min()
        top=np.sort(x)[::-1]; row.append(f"{nm} 연{x.sum()/yrs:+6.1f}% DD{dd:6.1f}% 상위5제외 연{(x.sum()-top[:5].sum())/yrs:+5.1f}%")
    print(f"{lab:16s}| "+" | ".join(row))
    if K==2:
        adds=[(pd.Timestamp(t["sig_t"],unit="s").year,r) for t in out for r in t["Ra"] if t["sig_t"]>=DES0]
        df=pd.DataFrame(adds,columns=["y","R"]); print(df.groupby("y").R.agg(["count","mean","sum"]).round(2).to_string())
        print("추가분 상위3 제외 평균", round(np.sort(df.R.values)[:-3].mean(),2), "· 최대 손실 추가", round(df.R.min(),2))
