"""v11.6 규칙 기계화 백테스트 (Coinbase 1H + Deribit 펀딩).

- 4H 종가마다 '미리 걸기' 지정가 후보(롱: 아래 지지, 숏: 위 저항)를 만들고
  프롬프트의 필터(근거 2+, 위치, 역추세, 장애물, 가중 손익비 2.5, 청산가 거리)를 적용한다.
- 통과·탈락 후보 모두 1H 봉으로 결과를 시뮬레이션(탈락 후보 = 섀도) → 필터 효과 검증.
- 기계화 한계: 추세선·패턴·다이버전스는 단순화(트랩 = 직전 저점 스윕 후 회복).
"""
import math
from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd

FEE = 0.0001          # 회당
SLIP = 0.001          # SL 슬리피지
H4 = 4 * 3600


@dataclass
class Params:
    lvl_bars: int = 72          # 레벨 탐색 4H 봉 수(12일, 모니터와 동일)
    tgt_bars: int = 180         # TP 구조 탐색(30일)
    reach_atr: float = 1.5      # 현재가에서 진입가까지 최대 거리(다음 실행까지 도달 가능)
    valid_h: int = 8            # 지정가 유효 시간
    min_conf: int = 2
    obstacle: bool = True
    obst_atr: float = 1.5
    rr_min: float = 2.5
    position_filter: bool = True
    counter_filter: bool = True
    max_hold_h: int = 14 * 24
    tp1_frac: float = 0.3


# ---------- 데이터 ----------
def load(data_dir):
    c = pd.read_csv(f"{data_dir}/coinbase_1h.csv").sort_values("t").drop_duplicates("t")
    c = c[c.v > 0].reset_index(drop=True)
    f = pd.read_csv(f"{data_dir}/deribit_funding_1h.csv").sort_values("t")
    f["fund"] = f.interest_8h * 100
    return c, f[["t", "fund"]]


def wilder_atr(h, l, c, n=14):
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    tr[0] = h[0] - l[0]
    atr = np.full(len(tr), np.nan)
    atr[n - 1] = tr[:n].mean()
    for i in range(n, len(tr)):
        atr[i] = (atr[i - 1] * (n - 1) + tr[i]) / n
    return atr


def rsi(c, n=14):
    d = np.diff(c, prepend=c[0])
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    au = pd.Series(up).ewm(alpha=1 / n, adjust=False).mean().values
    ad = pd.Series(dn).ewm(alpha=1 / n, adjust=False).mean().values
    return 100 - 100 / (1 + au / np.where(ad == 0, 1e-9, ad))


def build(c1h, fund):
    df = c1h.copy()
    df["k4"] = df.t - df.t % H4
    b4 = df.groupby("k4").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), v=("v", "sum"), n=("t", "size")).reset_index().rename(columns={"k4": "t"})
    b4 = b4[b4.n >= 3].reset_index(drop=True)
    b4["atr"] = wilder_atr(b4.h.values, b4.l.values, b4.c.values)
    df["kd"] = df.t - df.t % 86400
    d = df.groupby("kd").agg(h=("h", "max"), l=("l", "min"), c=("c", "last")).reset_index().rename(columns={"kd": "t"})
    d["ma20"] = d.c.rolling(20).mean()
    d["ma50"] = d.c.rolling(50).mean()
    d["ma200"] = d.c.rolling(200).mean()
    d["rsi"] = rsi(d.c.values)
    d["boxlo"] = d.l.rolling(20).min()
    d["boxhi"] = d.h.rolling(20).max()
    # 4H 결정 시점(봉 마감 = t+4h)에 '어제까지 완성된 일봉' 값 매핑
    b4["close_t"] = b4.t + H4
    d["avail_t"] = d.t + 86400
    b4 = pd.merge_asof(b4.sort_values("close_t"), d[["avail_t", "ma20", "ma50", "ma200", "rsi", "boxlo", "boxhi"]].sort_values("avail_t"),
                       left_on="close_t", right_on="avail_t", direction="backward")
    fund = fund.rename(columns={"t": "ft"})
    b4 = pd.merge_asof(b4.sort_values("close_t"), fund.sort_values("ft"), left_on="close_t", right_on="ft", direction="backward")
    return b4.reset_index(drop=True), df


# ---------- 레벨 ----------
def fractal_points(h, l, t):
    pts = []
    for i in range(1, len(h) - 1):
        if h[i] >= h[i - 1] and h[i] >= h[i + 1]:
            pts.append(("H", h[i], t[i], i))
        if l[i] <= l[i - 1] and l[i] <= l[i + 1]:
            pts.append(("L", l[i], t[i], i))
    return pts


def clusters(pts, tol):
    pts = sorted(pts, key=lambda p: p[1])
    out = []
    for p in pts:
        if out and p[1] - out[-1]["prices"][-1] <= tol:
            o = out[-1]
            o["prices"].append(p[1]); o["kinds"].add(p[0]); o["idx"].append(p[3])
        else:
            out.append({"prices": [p[1]], "kinds": {p[0]}, "idx": [p[3]]})
    for o in out:
        o["lo"], o["hi"] = min(o["prices"]), max(o["prices"])
        o["px"] = sum(o["prices"]) / len(o["prices"])
        o["touches"] = len(o["prices"])
    return out


def confluence(cl, atr, ma20, last_swing_L, last_swing_H):
    """근거 목록: 수평 S/R(기본) + 라운드 + MA20 + 직전 스윙 + 역할 전환(H·L 모두)."""
    tol = 0.3 * atr
    names = ["S/R"]
    rn = round(cl["px"] / 1000) * 1000
    if cl["lo"] - tol <= rn <= cl["hi"] + tol:
        names.append("라운드")
    if ma20 and not math.isnan(ma20) and cl["lo"] - tol <= ma20 <= cl["hi"] + tol:
        names.append("MA20")
    for s in (last_swing_L, last_swing_H):
        if s is not None and cl["lo"] - tol <= s <= cl["hi"] + tol:
            names.append("직전스윙"); break
    if cl["kinds"] == {"H", "L"} and cl["touches"] >= 2:
        names.append("역할전환")
    return names


# ---------- 후보 생성 ----------
def candidates(b4, p: Params):
    out = []
    H, L, C, T, A = b4.h.values, b4.l.values, b4.c.values, b4.t.values, b4.atr.values
    for i in range(max(p.tgt_bars, 30), len(b4)):
        atr, P = A[i], C[i]
        r = b4.iloc[i]
        if any(math.isnan(x) for x in (atr, r.ma200, r.boxlo)):
            continue
        s, e = i - p.lvl_bars + 1, i + 1
        pts = fractal_points(H[s:e], L[s:e], T[s:e])
        pts = [(k, v, t, j + s) for k, v, t, j in pts]
        # 진행 중이 아닌 마지막 봉의 고·저도 후보(모니터와 동일)
        pts += [("H", H[i], T[i], i), ("L", L[i], T[i], i)]
        cls = clusters(pts, 0.3 * atr)
        lastL = max((q for q in pts if q[0] == "L" and q[3] < i), key=lambda q: q[3], default=None)
        lastH = max((q for q in pts if q[0] == "H" and q[3] < i), key=lambda q: q[3], default=None)
        lastL = lastL[1] if lastL else None
        lastH = lastH[1] if lastH else None
        for cl in cls:
            cl["conf"] = confluence(cl, atr, r.ma20, lastL, lastH)
        tpts = fractal_points(H[i - p.tgt_bars + 1:i + 1], L[i - p.tgt_bars + 1:i + 1], T[i - p.tgt_bars + 1:i + 1])
        tcls = clusters([(k, v, t, j) for k, v, t, j in tpts], 0.3 * atr)

        boxlo, boxhi = r.boxlo, r.boxhi
        trend = (C[i] > boxhi and C[i - 1] > boxhi) or (C[i] < boxlo and C[i - 1] < boxlo)
        for side in ("long", "short"):
            sg = 1 if side == "long" else -1
            # 진입 레벨: 현재가 아래(롱)/위(숏), 1.5ATR 이내, 가장 가까운 것
            zone = [cl for cl in cls if (cl["hi"] < P if sg == 1 else cl["lo"] > P)
                    and abs((cl["hi"] if sg == 1 else cl["lo"]) - P) <= p.reach_atr * atr]
            if not zone:
                continue
            zone.sort(key=lambda cl: abs(cl["px"] - P))
            cl = zone[0]
            E = cl["hi"] if sg == 1 else cl["lo"]
            nconf = len(cl["conf"])
            # SL
            sl_raw = (cl["lo"] - 0.5 * atr) if sg == 1 else (cl["hi"] + 0.5 * atr)
            min_d = max(atr, E * 0.01)
            SL = min(sl_raw, E - min_d) if sg == 1 else max(sl_raw, E + min_d)
            sl_pct = abs(E - SL) / E
            # TP 구조: 30일 클러스터 + 12일 클러스터, 진입 방향 쪽
            tgt = sorted({round(x["lo"] if sg == 1 else x["hi"]) for x in tcls + cls
                          if (x["lo"] > E if sg == 1 else x["hi"] < E)}, reverse=(sg == -1))
            tp1_min = max(1.5 * atr, E * 0.02)
            tp1 = next((x for x in tgt if abs(x - E) >= tp1_min), None)
            tp2 = None
            if tp1 is not None:
                tp2 = next((x for x in tgt if abs(x - E) >= abs(tp1 - E) + atr), None)
                if tp2 is None:  # 구조 없으면 라운드 넘버(분석에서 '구조 미확인'으로 쓰던 방식)
                    base = tp1 + sg * atr
                    tp2 = math.ceil(base / 1000) * 1000 if sg == 1 else math.floor(base / 1000) * 1000
            # 장애물: 진입가에서 목표 방향 1.5ATR 안에 근거 2+ 레벨
            obst = [x for x in cls if x is not cl and len(x["conf"]) >= 2 and
                    (E < x["px"] <= E + p.obst_atr * atr if sg == 1 else E - p.obst_atr * atr <= x["px"] < E)]
            # 박스 위치
            pos = (E - boxlo) / (boxhi - boxlo) if boxhi > boxlo else 0.5
            third = "하단" if pos < 1 / 3 else ("상단" if pos > 2 / 3 else "중앙")
            pos_ok = trend or (third == "하단" if sg == 1 else third == "상단")
            counter = (P < r.ma50 and P < r.ma200) if sg == 1 else (P > r.ma50 and P > r.ma200)
            # 트랩 근사: 최근 3봉 안에 직전 20봉 저점(고점) 스윕 후 종가 회복
            trap = False
            for j in range(i - 2, i + 1):
                prev = L[j - 20:j].min() if sg == 1 else H[j - 20:j].max()
                if (L[j] < prev and C[i] > prev) if sg == 1 else (H[j] > prev and C[i] < prev):
                    trap = True
            ct_ok = (not counter) or ((r.rsi <= 30 if sg == 1 else r.rsi >= 70) and trap)
            # 가중 손익비(비용 포함)
            def R(tp):
                return (abs(tp - E) / E - 2 * FEE) / (sl_pct + 2 * FEE + SLIP)
            wrr = (p.tp1_frac * R(tp1) + (1 - p.tp1_frac) * R(tp2)) if tp1 else 0.0
            liq_ok = 0.15 >= 2 * sl_pct
            fb = r.fund
            fails = []
            if nconf < p.min_conf: fails.append("근거")
            if p.position_filter and not pos_ok: fails.append("위치")
            if p.counter_filter and not ct_ok: fails.append("역추세")
            if p.obstacle and obst: fails.append("장애물")
            if tp1 is None: fails.append("TP구조")
            elif wrr < p.rr_min: fails.append("손익비")
            if not liq_ok: fails.append("청산가")
            out.append(dict(i=i, t=int(T[i] + H4), side=side, E=E, SL=SL, TP1=tp1, TP2=tp2, atr=atr, P=P,
                            nconf=nconf, conf="+".join(cl["conf"]), touches=cl["touches"], wrr=wrr, sl_pct=sl_pct,
                            regime="추세" if trend else "박스", third=third, counter=counter, trap=trap,
                            rsi=r.rsi, fund=fb, atr_pct=atr / P * 100, n_obst=len(obst),
                            fails=",".join(fails), passed=not fails))
    return pd.DataFrame(out)


# ---------- 시뮬레이션 ----------
def swing_low_before(b4, i, sg):
    """i번째 4H 봉까지 확정된 마지막 프랙탈 저점(롱)/고점(숏)."""
    for j in range(i - 1, max(i - 40, 1), -1):
        if sg == 1 and b4.l.iat[j] <= b4.l.iat[j - 1] and b4.l.iat[j] <= b4.l.iat[j + 1]:
            return b4.l.iat[j]
        if sg == -1 and b4.h.iat[j] >= b4.h.iat[j - 1] and b4.h.iat[j] >= b4.h.iat[j + 1]:
            return b4.h.iat[j]
    return None


def simulate(cands, h1, b4, p: Params):
    t1, hh, ll, cc = h1.t.values, h1.h.values, h1.l.values, h1.c.values
    b4t = b4.t.values
    res = []
    for c in cands.itertuples():
        if c.TP1 is None or (isinstance(c.TP1, float) and math.isnan(c.TP1)):
            res.append(dict(filled=False, R=np.nan, tp1=False, outcome="TP없음", mfe=np.nan, mae=np.nan, hold_h=np.nan)); continue
        sg = 1 if c.side == "long" else -1
        k = np.searchsorted(t1, c.t)
        fill = None
        for j in range(k, min(k + p.valid_h, len(t1))):
            if (ll[j] <= c.E) if sg == 1 else (hh[j] >= c.E):
                fill = j; break
        if fill is None:
            res.append(dict(filled=False, R=np.nan, tp1=False, outcome="미체결", mfe=np.nan, mae=np.nan, hold_h=np.nan)); continue
        E, SL, risk = c.E, c.SL, abs(c.E - c.SL)
        rem, pnl, tp1hit, outcome = 1.0, 0.0, False, None
        mfe = mae = 0.0
        last4 = None
        for j in range(fill, min(fill + p.max_hold_h, len(t1))):
            hi, lo = hh[j], ll[j]
            fav = (hi - E) if sg == 1 else (E - lo)
            adv = (E - lo) if sg == 1 else (hi - E)
            # 트레일링: TP1 후 4H 봉 마감마다 스윙 바깥 + 0.5ATR (불리한 방향 금지)
            if tp1hit:
                k4 = np.searchsorted(b4t, t1[j], side="right") - 1
                if k4 != last4 and k4 > 2:
                    last4 = k4
                    sw = swing_low_before(b4, k4, sg)
                    if sw is not None:
                        a = b4.atr.iat[k4 - 1]
                        nsl = sw - 0.5 * a if sg == 1 else sw + 0.5 * a
                        SL = max(SL, nsl) if sg == 1 else min(SL, nsl)
            hit_sl = (lo <= SL) if sg == 1 else (hi >= SL)
            hit_tp1 = (not tp1hit) and ((hi >= c.TP1) if sg == 1 else (lo <= c.TP1))
            hit_tp2 = (hi >= c.TP2) if sg == 1 else (lo <= c.TP2)
            if hit_sl:  # 같은 봉이면 SL 우선
                px = SL * (1 - sg * SLIP)
                pnl += rem * (sg * (px - E) - (E + px) * FEE)
                rem = 0; outcome = "TP1후SL" if tp1hit else "SL"
                mae = max(mae, adv if not tp1hit else mae)
                break
            mfe, mae = max(mfe, fav), max(mae, adv)
            if hit_tp1:
                pnl += p.tp1_frac * (sg * (c.TP1 - E) - (E + c.TP1) * FEE)
                rem -= p.tp1_frac; tp1hit = True
                SL = max(SL, E * 1.01) if sg == 1 else min(SL, E * 0.99)
            if tp1hit and hit_tp2:
                pnl += rem * (sg * (c.TP2 - E) - (E + c.TP2) * FEE)
                rem = 0; outcome = "TP2"; break
        if rem > 0:
            px = cc[j]
            pnl += rem * (sg * (px - E) - (E + px) * FEE)
            outcome = "시간청산"
        res.append(dict(filled=True, R=pnl / risk, tp1=tp1hit, outcome=outcome,
                        mfe=mfe / c.atr, mae=mae / c.atr, hold_h=j - fill + 1))
    return pd.concat([cands.reset_index(drop=True), pd.DataFrame(res)], axis=1)


def dedupe(c, hours=24, atr_k=0.5):
    """같은 방향·비슷한 진입가(0.5ATR)의 후보는 24시간 안에 한 번만(매 실행 재제시 중복 제거)."""
    keep, last = [], {}
    for r in c.sort_values("t").itertuples():
        key = r.side
        prev = last.get(key)
        if prev and r.t - prev[0] < hours * 3600 and abs(r.E - prev[1]) <= atr_k * r.atr:
            continue
        last[key] = (r.t, r.E)
        keep.append(r.Index)
    return c.loc[keep]
