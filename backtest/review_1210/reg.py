"""정규(레벨 반전 지정가): engine.py 그대로 import, 현재 규칙 = 손익비 필터 없음, 역추세 금지(예외 없음)."""
import sys, pickle, time
sys.path.insert(0, "/tmp/bt/bt/backtest")
import numpy as np, pandas as pd
from engine import load, build, candidates, simulate, dedupe, Params
sys.path.insert(0, "/tmp/review"); from core import stats, DES0, DES1
t0 = time.time()
c1h, fund = load("/tmp/bt/bt/backtest/data"); b4, h1 = build(c1h, fund)
p = Params(rr_min=-1e9)
cands = candidates(b4, p)
print("후보", len(cands), round(time.time() - t0))
fails = cands.fails.fillna("").str.split(",")
ok = fails.apply(lambda f: all(x in ("", "역추세", "손익비") for x in f)) & (~cands.counter.astype(bool))
cur = cands[ok]
cur = dedupe(cur)
res = simulate(cur, h1, b4, p)
pickle.dump(res, open("/tmp/review/reg.pkl", "wb"))
res = res[res.filled].sort_values("t")
# 포지션 1개
keep, busy = [], -1
for r in res.itertuples():
    if r.t < busy: continue
    keep.append(r.Index); busy = r.t + r.hold_h * 3600
res1 = res.loc[keep]
END = int(c1h.t.max())
for lab, df in (("전체 체결(중복 허용)", res), ("포지션 1개", res1)):
    a = df[(df.t >= DES0) & (df.t < DES1)].R.values; b = df[df.t >= DES1].R.values
    sa, sb = stats(a, 2.0), stats(b, (END - DES1) / 86400 / 365)
    f = lambda s: f"n{s['n']} {s['mean']:+.2f}R [{s['lo']:+.2f},{s['hi']:+.2f}] 승{s['win']*100:.0f}% DD{s['mdd']:+.1f}R 연패{s['streak']} 연{s['per_yr']:.0f}건"
    print(f"정규 {lab}: 설계 {f(sa)} | 확인 {f(sb)}")
print("소요", round(time.time() - t0))
