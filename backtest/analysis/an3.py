import pickle, numpy as np, pandas as pd
s,q=pickle.load(open("backtest/out/s.pkl","rb"))
pd.set_option("display.width",200); pd.set_option("display.float_format",lambda v:f"{v:.2f}")
f=s[s.filled & s.TP1.notna()].copy()
print("[위치×방향]"); print(f.groupby(["side","third","per"]).agg(n=("R","size"),TP1률=("tp1","mean"),R=("R","mean")).unstack())
print("[포지셔닝×방향]"); print(f.groupby(["side","posn","per"]).agg(n=("R","size"),R=("R","mean")).unstack())
print("[장애물 개수]"); f["ob"]=np.minimum(f.n_obst,2); print(f.groupby(["ob","per"]).agg(n=("R","size"),TP1률=("tp1","mean"),R=("R","mean")).unstack())
print("[근거 수]"); f["nc"]=np.minimum(f.nconf,3); print(f.groupby(["nc","per"]).agg(n=("R","size"),TP1률=("tp1","mean"),R=("R","mean")).unstack())
print("[터치 수]"); f["tc"]=np.minimum(f.touches,4); print(f.groupby(["tc","per"]).agg(n=("R","size"),TP1률=("tp1","mean"),R=("R","mean")).unstack())
