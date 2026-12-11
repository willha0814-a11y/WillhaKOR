"""독립 재현: H3 / H3-S 롱 / H3-S숏 / S4 ETF. 데이터 로드·지표·시뮬레이터.
모니터 계산 방식(calc.h3_state·h3_trail, 완성 일봉 MA)을 따름. 저장소 파일은 읽기만 한다."""
import json, sys
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd

D = "/home/claude/willhakor/backtest/data"
RECENT = "/home/claude/wk_main/output/bars_1h.json"
ET = ZoneInfo("America/New_York")
DES0, DES1 = pd.Timestamp("2023-07-01", tz="UTC").value // 10**9, pd.Timestamp("2025-07-01", tz="UTC").value // 10**9
FEE, SLIP = 0.0001, 0.001
H4 = 14400


def load():
    c = pd.read_csv(f"{D}/coinbase_1h.csv").sort_values("t").drop_duplicates("t")
    r = pd.DataFrame(json.load(open(RECENT)))[["t", "o", "h", "l", "c", "v"]]
    r = r.iloc[:-1]  # 마지막 봉은 미완성일 수 있어 제외
    c = pd.concat([c, r[r.t > c.t.max()]]).sort_values("t").reset_index(drop=True)
    f = pd.read_csv(f"{D}/deribit_funding_1h.csv")[["t", "interest_8h"]]
    c = c.merge(f, on="t", how="left"); c["fund"] = c.interest_8h.ffill().fillna(0)  # 8h 비율(소수)
    return c


def wilder(h, l, c, n=14):
    out = np.full(len(c), np.nan); a = None
    for i in range(1, len(c)):
        tr = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if i <= n:
            a = tr if a is None else a + tr
            if i == n: a /= n; out[i] = a
        else:
            a += (tr - a) / n; out[i] = a
    return out


def build(c):
    c = c.copy(); c["k4"] = c.t - c.t % H4
    b4 = c.groupby("k4").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), n=("t", "size")).reset_index().rename(columns={"k4": "t"})
    b4 = b4[b4.n == 4].reset_index(drop=True)   # 완성 4H만
    b4["tc"] = b4.t + H4
    b4["atr"] = wilder(b4.h.values, b4.l.values, b4.c.values)
    c["kd"] = c.t - c.t % 86400
    d = c.groupby("kd").agg(c=("c", "last"), n=("t", "size")).reset_index().rename(columns={"kd": "t"})
    d = d[d.n == 24]
    d["ma50"] = d.c.rolling(50).mean(); d["ma200"] = d.c.rolling(200).mean()
    d["ma200_20"] = d.ma200.shift(20)
    d["avail"] = d.t + 86400   # 완성 일봉만: 그날 마감 이후에만 사용
    b4 = pd.merge_asof(b4.sort_values("tc"), d[["avail", "ma50", "ma200", "ma200_20"]].sort_values("avail"),
                       left_on="tc", right_on="avail", direction="backward")
    return c.reset_index(drop=True), b4.reset_index(drop=True)


class Sim:
    def __init__(s, c, b4):
        s.T, s.O, s.H, s.L, s.C, s.F = (c[k].values for k in ["t", "o", "h", "l", "c", "fund"])
        s.idx = {t: i for i, t in enumerate(s.T)}
        s.b4 = b4; s.atr_at_close = dict(zip(b4.tc.values, b4.atr.values))

    def run(s, j, side, k_sl, atr0, m=3.0, days=14, fixed_atr=False, ext_from_entry=False, gap=True):
        """j: 진입 1H 인덱스(시가). 반환 dict 또는 None(SL>12%)."""
        T, O, H, L, C = s.T, s.O, s.H, s.L, s.C
        e = O[j]; sl0 = e - side * k_sl * atr0; d = abs(e - sl0)
        if d / e > 0.12: return None
        cur = sl0; ext = e if ext_from_entry else None; end = T[j] + days * 86400; k = j; fund = 0.0
        px = None; how = None
        while k < len(T):
            if T[k] >= end:
                px = O[k]; how = "time"; break
            fund += side * s.F[k] / 8 * C[k]   # 롱이 양(+) 펀딩을 냄(비용)
            if (L[k] <= cur) if side > 0 else (H[k] >= cur):
                base = (min(O[k], cur) if side > 0 else max(O[k], cur)) if gap else cur
                px = base * (1 - side * SLIP); how = "sl"; break
            tclose = T[k] + 3600
            if tclose % H4 == 0 and tclose in s.atr_at_close:
                ext = C[k] if ext is None else (max(ext, C[k]) if side > 0 else min(ext, C[k]))
                a = atr0 if fixed_atr else s.atr_at_close[tclose]
                nsl = ext - side * m * a
                cur = max(cur, nsl) if side > 0 else min(cur, nsl)
            k += 1
        if px is None:
            return dict(open=True, R=((C[-1] - e) * side - FEE * (e + C[-1])) / d, exit_t=9e18, e=e, sl_pct=d / e)
        R = ((px - e) * side - FEE * (e + px)) / d
        return dict(open=False, R=R, Rf=R - fund / d, exit_t=T[k], e=e, sl_pct=d / e, how=how)


def brk_signals(b4, N, side):
    H, L, C = b4.h.values, b4.l.values, b4.c.values
    out = []
    for i in range(N, len(b4)):
        if np.isnan(b4.atr.values[i]): continue
        lvl = H[i - N:i].max() if side > 0 else L[i - N:i].min()
        if (C[i] > lvl) if side > 0 else (C[i] < lvl): out.append(i)
    return out


def ma_ok(b4, i, side):
    m = b4.ma200.values[i]
    if np.isnan(m): return False
    return b4.c.values[i] > m if side > 0 else b4.c.values[i] < m


def bear_ok(b4, i):
    r = b4.iloc[i]
    return (not np.isnan(r.ma200_20)) and r.ma50 < r.ma200 and r.ma200 < r.ma200_20 and r.c < r.ma200


def etf_series():
    sys.path.insert(0, "/home/claude/wk_main")
    from monitor.flows import parse_farside
    return parse_farside(open(f"{D}/farside_all.html").read())


def etf_entry_t(date_str, hour=11):
    d = pd.Timestamp(date_str) + pd.Timedelta(days=1)
    t = pd.Timestamp(year=d.year, month=d.month, day=d.day, hour=hour, tz=ET)
    return int(t.tz_convert("UTC").timestamp())


def gen_trades(sim, c, b4, strat, **kw):
    """모든 신호의 거래(포지션 제한 없음). 반환 list of dict(sig_t, entry_t, side, ...)."""
    out = []
    TC, ATR = b4.tc.values, b4.atr.values
    if strat in ("H3", "H3-S", "H3-S숏", "H3롱", "H3숏"):
        N = 120 if strat.startswith("H3") and not strat.startswith("H3-S") else 42
        k_sl = 2.0 if N == 120 else 1.5
        sides = {"H3": (1, -1), "H3롱": (1,), "H3숏": (-1,), "H3-S": (1,), "H3-S숏": (-1,)}[strat]
        filt = kw.pop("filt", "ma")
        for sd in sides:
            for i in brk_signals(b4, N, sd):
                if strat == "H3-S숏":
                    if not bear_ok(b4, i): continue
                elif filt == "ma" and not ma_ok(b4, i, sd): continue
                elif filt == "anti" and (np.isnan(b4.ma200.values[i]) or ma_ok(b4, i, sd)): continue
                j = sim.idx.get(TC[i])
                if j is None: continue
                r = sim.run(j, sd, kw.get("k_sl", k_sl), ATR[i], **{k: v for k, v in kw.items() if k != "k_sl"})
                if r is None: continue
                out.append(dict(strat=strat, sig_t=int(TC[i]), entry_t=int(TC[i]), side=sd, **r))
    elif strat == "S4":
        thr = kw.pop("thr", 300); hour = kw.pop("hour", 11)
        for row in etf_series():
            if abs(row["total"]) < thr: continue
            sd = 1 if row["total"] > 0 else -1
            te = etf_entry_t(row["date"], hour)
            j = int(np.searchsorted(sim.T, te))
            if j >= len(sim.T): continue
            k4 = int(np.searchsorted(TC, sim.T[j], side="right")) - 1   # 진입 시점에 완성된 마지막 4H 봉
            r = sim.run(j, sd, kw.get("k_sl", 1.5), ATR[k4], **{k: v for k, v in kw.items() if k != "k_sl"})
            if r is None: continue
            out.append(dict(strat="S4", sig_t=int(sim.T[j]), entry_t=int(sim.T[j]), side=sd, flow=row["total"], date=row["date"], **r))
    return sorted(out, key=lambda x: x["entry_t"])


def one_pos(trades, prio=None):
    """포지션 1개: 진입 시각이 직전 청산 이후인 것만. prio: 같은 시각 우선순위."""
    prio = prio or {}
    trades = sorted(trades, key=lambda x: (x["entry_t"], prio.get(x["strat"], 9)))
    out, busy = [], -1
    for t in trades:
        if t["entry_t"] < busy: continue
        out.append(t); busy = t["exit_t"]
    return out


def stats(R, years, rng=np.random.default_rng(0)):
    R = np.asarray(R, float)
    if len(R) == 0: return dict(n=0)
    bs = rng.choice(R, (10000, len(R))).mean(1)
    cum = np.cumsum(R); dd = (cum - np.maximum.accumulate(np.r_[0, cum])[1:]).min()
    ls = cur = 0
    for x in R:
        cur = cur + 1 if x <= 0 else 0; ls = max(ls, cur)
    return dict(n=len(R), mean=R.mean(), lo=np.percentile(bs, 5), hi=np.percentile(bs, 95), win=(R > 0).mean(),
                mdd=dd, streak=ls, per_yr=len(R) / years, sum=R.sum())
