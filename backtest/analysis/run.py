import sys, time, pickle
sys.path.insert(0, "backtest")
from engine import *
t0=time.time()
c1h, fund = load("backtest/data")
b4, h1 = build(c1h, fund)
p = Params()
cands = candidates(b4, p)
print("cands", len(cands), round(time.time()-t0,1))
cands = dedupe(cands)
sim = simulate(cands, h1, b4, p)
print("sim", len(sim), round(time.time()-t0,1))
pickle.dump((b4, h1, sim), open("backtest/out/base.pkl","wb"))
