"""A: 장애물 기준 변형 백테스트. engine.candidates를 복제해 장애물 정보를 풍부하게 기록."""
import sys, math, json, pickle, time
sys.path.insert(0, "/tmp/bt/bt/backtest")
import numpy as np, pandas as pd
import engine as eg
from engine import Params, fractal_points, clusters, confluence, FEE, SLIP, H4

c1h, fund = eg.load("/tmp/bt/bt/backtest/data")
ext = pd.DataFrame(json.load(open("/home/claude/willhakor/output/bars_1h.json")))
ext = ext[ext.t > c1h.t.max()][["t","o","h","l","c","v"]]
c1h = pd.concat([c1h, ext]).sort_values("t").drop_duplicates("t").reset_index(drop=True)
b4, h1 = eg.build(c1h, fund)
p = Params()

def cands(b4, p):
    out = []
    H, L, C, T, A, V = b4.h.values, b4.l.values, b4.c.values, b4.t.values, b4.atr.values, b4.v.values
    for i in range(max(p.tgt_bars, 30), len(b4)):
        atr, P = A[i], C[i]; r = b4.iloc[i]
        if any(math.isnan(x) for x in (atr, r.ma200, r.boxlo)): continue
        s, e = i - p.lvl_bars + 1, i + 1
        pts = [(k, v, t, j + s) for k, v, t, j in fractal_points(H[s:e], L[s:e], T[s:e])]
        pts += [("H", H[i], T[i], i), ("L", L[i], T[i], i)]
        cls = clusters(pts, 0.3 * atr)
        lastL = max((q for q in pts if q[0] == "L" and q[3] < i), key=lambda q: q[3], default=None)
        lastH = max((q for q in pts if q[0] == "H" and q[3] < i), key=lambda q: q[3], default=None)
        lastL = lastL[1] if lastL else None; lastH = lastH[1] if lastH else None
        for cl in cls: cl["conf"] = confluence(cl, atr, r.ma20, lastL, lastH)
        tpts = fractal_points(H[i-p.tgt_bars+1:i+1], L[i-p.tgt_bars+1:i+1], T[i-p.tgt_bars+1:i+1])
        tcls = clusters(list(tpts), 0.3 * atr)
        boxlo, boxhi = r.boxlo, r.boxhi
        trend = (C[i] > boxhi and C[i-1] > boxhi) or (C[i] < boxlo and C[i-1] < boxlo)
        vmed = np.median(V[max(0, i-120):i+1])
        for side in ("long", "short"):
            sg = 1 if side == "long" else -1
            zone = [cl for cl in cls if (cl["hi"] < P if sg == 1 else cl["lo"] > P)
                    and abs((cl["hi"] if sg == 1 else cl["lo"]) - P) <= p.reach_atr * atr]
            if not zone: continue
            zone.sort(key=lambda cl: abs(cl["px"] - P)); cl = zone[0]
            E = cl["hi"] if sg == 1 else cl["lo"]
            sl_raw = (cl["lo"] - 0.5*atr) if sg == 1 else (cl["hi"] + 0.5*atr)
            min_d = max(atr, E*0.01)
            SL = min(sl_raw, E - min_d) if sg == 1 else max(sl_raw, E + min_d)
            sl_pct = abs(E-SL)/E
            tgt = sorted({round(x["lo"] if sg == 1 else x["hi"]) for x in tcls + cls
                          if (x["lo"] > E if sg == 1 else x["hi"] < E)}, reverse=(sg == -1))
            tp1_min = max(1.5*atr, E*0.02)
            tp1 = next((x for x in tgt if abs(x-E) >= tp1_min), None); tp2 = None
            if tp1 is not None:
                tp2 = next((x for x in tgt if abs(x-E) >= abs(tp1-E) + atr), None)
                if tp2 is None:
                    base = tp1 + sg*atr
                    tp2 = math.ceil(base/1000)*1000 if sg == 1 else math.floor(base/1000)*1000
            # 장애물 후보: 목표 방향 3ATR 안 근거2+ 레벨 전부 기록
            obs = []
            for x in cls:
                if x is cl or len(x["conf"]) < 2: continue
                d = (x["px"] - E) * sg
                if 0 < d <= 3*atr:
                    # 강도 근사: 터치·H/L 겸용·두께·거래량
                    vol = max(V[j] for j in x["idx"]) / vmed if vmed else 1
                    sc = min(x["touches"], 4) / 2 + (1 if x["kinds"] == {"H","L"} else 0) + min((x["hi"]-x["lo"])/atr/0.3, 2) + (2 if vol >= 2 else 1 if vol >= 1 else 0)
                    obs.append((d/atr, x["touches"], round(sc, 1), x["px"]))
            obs.sort()
            pos = (E-boxlo)/(boxhi-boxlo) if boxhi > boxlo else 0.5
            third = "하단" if pos < 1/3 else ("상단" if pos > 2/3 else "중앙")
            pos_ok = trend or (third == "하단" if sg == 1 else third == "상단")
            counter = (P < r.ma50 and P < r.ma200) if sg == 1 else (P > r.ma50 and P > r.ma200)
            fails = []
            if len(cl["conf"]) < 2: fails.append("근거")
            if not pos_ok: fails.append("위치")
            if counter: fails.append("역추세")     # v13.5: 예외 폐지
            if tp1 is None: fails.append("TP구조")
            if not (0.15 >= 2*sl_pct): fails.append("청산가")
            out.append(dict(i=i, t=int(T[i]+H4), side=side, E=E, SL=SL, TP1=tp1, TP2=tp2, atr=atr, P=P,
                            nconf=len(cl["conf"]), sl_pct=sl_pct, sl_atr=abs(E-SL)/atr, tp1_atr=(abs(tp1-E)/atr if tp1 else np.nan),
                            fund=r.fund, atr_pct=atr/P*100, obs=obs, d1=(obs[0][0] if obs else np.nan),
                            touch1=(obs[0][1] if obs else 0), sc1=(obs[0][2] if obs else 0),
                            fails=",".join(fails), base_ok=not fails))
    return pd.DataFrame(out)

t0 = time.time()
cd = cands(b4, p); print("cands", len(cd), round(time.time()-t0))
cd = eg.dedupe(cd)
sim = eg.simulate(cd, h1, b4, p); print("sim", len(sim), round(time.time()-t0))
# 변형 V5: TP1을 첫 장애물 0.2ATR 앞으로(장애물이 1.5ATR 안일 때), 재시뮬
alt = cd.copy()
def tp_before(r):
    if not r.obs or r.obs[0][0] > 1.5: return r.TP1
    sg = 1 if r.side == "long" else -1
    return r.E + sg*(r.obs[0][0]-0.2)*r.atr
alt["TP1"] = alt.apply(tp_before, axis=1)
sim5 = eg.simulate(alt, h1, b4, p)
pickle.dump((b4, sim, sim5), open("/tmp/bt/work/obst.pkl", "wb"))
print("done", round(time.time()-t0))
