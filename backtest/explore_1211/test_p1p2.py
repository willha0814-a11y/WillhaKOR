"""12/11 사전 등록 P1(배분)·P2(S4 불타기) 시험. PREREG.md 기준 그대로."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core
from core import *

FEE_ALT = 0.0005
def setup(fee):
    core.FEE = fee
    c = load(); c, b4 = build(c); sim = Sim(c, b4)
    return c, b4, sim

def per(trs, key="R", w=None):
    """구간별 (n, 연%, 최대DD%, 합계) w: strat->% 위험"""
    out = {}
    for lab, a, b in [("설계", DES0, DES1), ("확인", DES1, 10**12), ("전체", DES0, 10**12)]:
        sub = sorted([t for t in trs if a <= t["sig_t"] < b and not t["open"]], key=lambda t: t["exit_t"])
        x = np.array([t[key] * (w[t["strat"]] if w else 1) for t in sub])
        yrs = (min(b, END) - a) / 86400 / 365.25
        cum = np.cumsum(x) if len(x) else np.array([0.0])
        dd = (cum - np.maximum.accumulate(np.r_[0, cum])[1:]).min() if len(x) else 0
        out[lab] = dict(n=len(x), yr=x.sum() / yrs, dd=dd, sum=x.sum(), x=x, sub=sub)
    return out

# ---------- P2 시뮬: S4 기본 + 추가 진입 ----------
def s4_pyr(sim, b4, X, K, flows, thr=300, hour=11):
    T, O, H, L, C = sim.T, sim.O, sim.H, sim.L, sim.C
    TC, ATR = b4.tc.values, b4.atr.values
    sigs = []
    for row in flows:
        if abs(row["total"]) < thr: continue
        te = etf_entry_t(row["date"], hour); j = int(np.searchsorted(T, te))
        if j >= len(T): continue
        k4 = int(np.searchsorted(TC, T[j], side="right")) - 1
        sigs.append((j, 1 if row["total"] > 0 else -1, ATR[k4]))
    sigs.sort()
    out = []; busy = -1
    for si, (j, sd, a0) in enumerate(sigs):
        if T[j] < busy: continue
        e = O[j]; d = 1.5 * a0
        if d / e > 0.12: continue
        cur = e - sd * d; ext = None; end = T[j] + 14 * 86400
        adds = []   # (entry, d_add)
        pend = [s for s in sigs[si + 1:] if s[1] == sd]
        k = j; px = None
        while k < len(T):
            if T[k] >= end: px = O[k]; break
            # 추가 진입 시각 도달(시가 기준)
            while pend and pend[0][0] <= k:
                pj, _, pa = pend.pop(0)
                if pj == k and len(adds) < K:
                    pr = (O[k] - e) * sd / d
                    da = 1.5 * pa
                    if pr >= X and da / O[k] <= 0.12:
                        adds.append((O[k], da))
                        nsl = O[k] - sd * da
                        cur = max(cur, nsl) if sd > 0 else min(cur, nsl)
            if (L[k] <= cur) if sd > 0 else (H[k] >= cur):
                base = min(O[k], cur) if sd > 0 else max(O[k], cur)
                px = base * (1 - sd * SLIP); break
            tclose = T[k] + 3600
            if tclose % H4 == 0 and tclose in sim.atr_at_close:
                ext = C[k] if ext is None else (max(ext, C[k]) if sd > 0 else min(ext, C[k]))
                nsl = ext - sd * 3.0 * sim.atr_at_close[tclose]
                cur = max(cur, nsl) if sd > 0 else min(cur, nsl)
            k += 1
        if px is None:
            continue   # 미청산 제외
        Rb = ((px - e) * sd - core.FEE * (e + px)) / d
        Ra = [((px - ae) * sd - core.FEE * (ae + px)) / ad for ae, ad in adds]
        out.append(dict(strat="S4", sig_t=int(T[j]), exit_t=int(T[k]), side=sd, open=False, R=Rb + sum(Ra), Rb=Rb, Radds=Ra, nadd=len(adds)))
        busy = T[k]
    return out

def boot_1y(x_monthly, n=10000, rng=np.random.default_rng(1)):
    m = np.asarray(x_monthly); B = 3
    res = []
    for _ in range(n):
        s = []
        while len(s) < 12:
            i = rng.integers(0, len(m) - B + 1); s.extend(m[i:i + B])
        res.append(sum(s[:12]))
    return np.percentile(res, 5), np.percentile(res, 50)

def monthly(sub, w):
    s = {}
    for t in sub:
        p = pd.Timestamp(t["exit_t"], unit="s").to_period("M"); s[p] = s.get(p, 0) + t["R"] * w[t["strat"]]
    idx = pd.period_range(pd.Timestamp(DES0, unit="s").to_period("M"), pd.Timestamp(END, unit="s").to_period("M"), freq="M")
    return [s.get(p, 0.0) for p in idx]

def line(name, r):
    return " | ".join(f"{k} n{v['n']:3d} 연{v['yr']:+6.1f}% DD{v['dd']:+6.1f}%" for k, v in r.items())

if __name__ == "__main__":
    for fee in (0.0001, FEE_ALT):
        c, b4, sim = setup(fee)
        END = int(c.t.max()); globals()["END"] = END
        H = gen_trades(sim, c, b4, "H3"); S = gen_trades(sim, c, b4, "S4")
        print(f"\n######## 수수료 {fee*100:.2f}%/측 · 데이터 끝 {pd.Timestamp(END, unit='s')}")
        A = one_pos(H + S, prio={"H3": 0, "S4": 1}); Bp = one_pos(H + S, prio={"S4": 0, "H3": 1})
        cfg = {"A 현행 H3 2/S4 1": (A, {"H3": 2, "S4": 1}),
               "P1a S4 2/H3 1 (H3 우선)": (A, {"H3": 1, "S4": 2}),
               "P1b S4 2/H3 1 (S4 우선)": (Bp, {"H3": 1, "S4": 2}),
               "P1c S4 1.5/H3 1": (A, {"H3": 1, "S4": 1.5}),
               "P1d S4 2/H3 1.5": (A, {"H3": 1.5, "S4": 2})}
        res = {}
        for nm, (tr, w) in cfg.items():
            r = per(tr, w=w); res[nm] = r
            ratio = {k: (v["yr"] / abs(v["dd"]) if v["dd"] else 0) for k, v in r.items()}
            sub = r["전체"]["sub"]; xs = sorted([t["R"] * w[t["strat"]] for t in sub], reverse=True)
            p5, p50 = boot_1y(monthly(sub, w))
            print(f"{nm:24s} {line(nm, r)} | 수익/DD 설계{ratio['설계']:.2f} 확인{ratio['확인']:.2f} 전체{ratio['전체']:.2f} | 상위5 제외 {sum(xs[5:]):+.1f}% | 1년 P5 {p5:+.1f}% P50 {p50:+.1f}%")
        # P2
        flows = etf_series()
        base = s4_pyr(sim, b4, 0, 0, flows)
        rb = per(base)
        print(f"\nP2 기준 S4 단독(추가 없음) {line('', rb)}")
        for K in (1, 2):
            for X in (0.0, 0.5, 1.0):
                p = s4_pyr(sim, b4, X, K, flows); rp = per(p)
                inc = {k: rp[k]["yr"] - rb[k]["yr"] for k in rp}
                addR = {}
                for lab, a, b in [("설계", DES0, DES1), ("확인", DES1, 10**12)]:
                    ar = [x for t in p if a <= t["sig_t"] < b for x in t["Radds"]]
                    addR[lab] = (len(ar), np.mean(ar) if ar else float("nan"))
                tag = "P2a" if (X == 0.5 and K == 1) else "   "
                print(f"{tag} X={X} K={K}  증분 R/년 설계{inc['설계']:+.2f} 확인{inc['확인']:+.2f} | 추가 설계 n{addR['설계'][0]} 평균{addR['설계'][1]:+.2f}R 확인 n{addR['확인'][0]} 평균{addR['확인'][1]:+.2f}R | {line('', rp)}")
