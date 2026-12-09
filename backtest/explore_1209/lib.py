import json, numpy as np, pandas as pd
SPLIT = pd.Timestamp("2025-07-01", tz="UTC"); START = pd.Timestamp("2023-06-20", tz="UTC")
def load(D, recent):
    c = pd.read_csv(f"{D}/coinbase_1h.csv").sort_values("t").drop_duplicates("t"); c = c[c.v > 0]
    r = pd.DataFrame(json.load(open(recent)))[["t","o","h","l","c","v"]]
    c = pd.concat([c, r[r.t > c.t.max()]]).sort_values("t").reset_index(drop=True)
    f = pd.read_csv(f"{D}/deribit_funding_1h.csv"); f["fund"] = f.interest_8h*100
    c = c.merge(f[["t","fund"]], on="t", how="left"); c["fund"] = c.fund.ffill()
    c["dt"] = pd.to_datetime(c.t, unit="s", utc=True)
    h4 = c.set_index("dt").resample("4h").agg({"t":"first","o":"first","h":"max","l":"min","c":"last","fund":"min"}).dropna().reset_index()
    h4["tc"] = h4.t + 4*3600
    pc = h4.c.shift(); tr = np.maximum(h4.h-h4.l, np.maximum((h4.h-pc).abs(), (h4.l-pc).abs()))
    h4["atr"] = tr.ewm(alpha=1/14, adjust=False).mean(); h4["f24"] = h4.fund.rolling(6).min(); h4["f24x"] = h4.fund.rolling(6).max()
    d1 = c.set_index("dt").c.resample("1D").last().dropna()
    dd = d1.diff(); up = dd.clip(lower=0).ewm(alpha=1/14, adjust=False).mean(); dn = (-dd.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    daily = pd.DataFrame({"ma50": d1.rolling(50).mean(), "ma200": d1.rolling(200).mean(), "rsi": 100-100/(1+up/dn)})
    daily.index = daily.index + pd.Timedelta(days=1)
    for k in daily: h4[k] = daily[k].reindex(h4.dt, method="ffill").values
    return c.reset_index(drop=True), h4

class Sim:
    def __init__(s, c, h4):
        s.T, s.O, s.H, s.L, s.C = (c[k].values for k in ["t","o","h","l","c"]); s.idx = {t:i for i,t in enumerate(s.T)}; s.h4 = h4
    def run(s, t_entry, side, e, sl, mode, atr, m=3.0, tp_r=2.0, days=14, fee=0.0001, slip=0.001, limit=None):
        """side +1 롱 / -1 숏. e=None이면 t_entry 1H 시가 진입. 반환 (R, 종료 t)"""
        j = s.idx.get(t_entry)
        if j is None: return None
        T,O,H,L,C = s.T,s.O,s.H,s.L,s.C
        if e is None: e = O[j]
        d = (e - sl)*side
        if d <= e*0.005: return None
        cur = sl; ext = e; end = T[j] + days*86400; tp = e + side*tp_r*d; k = j
        while k < len(T) and T[k] < end:
            if (L[k] <= cur) if side > 0 else (H[k] >= cur):
                px = cur*(1 - side*slip); return ((px-e)*side - fee*2*e)/d, T[k]
            if mode == "tp" and ((H[k] >= tp) if side > 0 else (L[k] <= tp)):
                return ((tp-e)*side - fee*2*e)/d, T[k]
            if mode == "trail" and (T[k]+3600) % 14400 == 0:
                ext = max(ext, C[k]) if side > 0 else min(ext, C[k])
                cur = max(cur, ext - m*atr) if side > 0 else min(cur, ext + m*atr)
            k += 1
        if k >= len(T): return ((C[-1]-e)*side - fee*2*e)/d, -1   # 진행 중(데이터 끝)
        return ((C[k-1]-e)*side - fee*2*e)/d, T[k-1]

def summ(rows):
    a = np.array([r for t,r in rows if START <= t < SPLIT]); b = np.array([r for t,r in rows if t >= SPLIT])
    return a, b
def fmt(x): return f"n{len(x)} {x.mean():+.2f}" if len(x) else "n0"
