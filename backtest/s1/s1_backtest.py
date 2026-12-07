"""단기(S1) + H3 백테스트 (사전 등록 규칙, 2026-12-06).

규칙은 skill short.md v13.7.1을 기계적으로 근사:
- 결정 시각: ET 08:30·12:30·16:30·20:30, 그 시각까지 마감된 1H 봉만 사용
- 방향: 일봉(UTC) MA50·MA200 둘 다 위 = 롱만 / 둘 다 아래 = 숏만 / 그 외 없음
- S1-A 눌림: 방향 반대쪽(숏=위)의 1H EMA20·48h 1H 프랙탈 레벨 중 현재가에서 0.3~3×ATR1h 떨어진 가장 가까운 것에 지정가
- S1-B 돌파 리테스트: 최근 3개 1H 종가가 48h 프랙탈 레벨을 추세 방향으로 넘은 경우 그 레벨에 지정가
- SL = 진입가 너머 가장 가까운 프랙탈 + 0.3×ATR1h, 최소 max(1%, 1×ATR1h), 2.5% 초과면 없음
- TP = 진입가 앞쪽(목표 방향) 가장 가까운 프랙탈/EMA ∓0.1×ATR1h, ≥1%, 순손익비 ≥1.5 아니면 없음
- 실행당 1개(손익비 높은 쪽), 포지션 1개, 하루(ET) 신규 2건, 하루 손실 −2R(=−1%) 도달 시 그날 중지
- 지정가는 결정 시각 다음 정시 봉부터 다음 결정 시각까지 유효. 체결 봉은 SL만 확인(보수적)
- 같은 봉 SL·TP 동시 = SL. 체결 후 36시간 경과 봉 종가로 청산
- 비용: 수수료 왕복 0.02%(현행) / 0.10%(2027 가정), SL 슬리피지 0.1%, Deribit 펀딩 실제값
"""
import csv
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
D = sys.argv[1]


def load():
    bars = []
    with open(f"{D}/coinbase_1h.csv") as f:
        for r in csv.DictReader(f):
            bars.append({k: float(r[k]) for k in "ohlc"} | {"t": int(r["t"])})
    fund = {}
    with open(f"{D}/deribit_funding_1h.csv") as f:
        for r in csv.DictReader(f):
            fund[int(r["t"])] = float(r["interest_8h"]) / 8 * 100  # %/시간
    return bars, fund


def atr_series(b, n=14):
    out, a = [None] * len(b), None
    for i in range(1, len(b)):
        tr = max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"]))
        if i <= n:
            a = tr if a is None else a + tr
            if i == n:
                a /= n
                out[i] = a
        else:
            a += (tr - a) / n
            out[i] = a
    return out


def ema_series(c, n=20):
    out, e, k = [None] * len(c), None, 2 / (n + 1)
    for i, v in enumerate(c):
        if i == n - 1:
            e = sum(c[:n]) / n
        elif i >= n:
            e = v * k + (1 - k) * e
        out[i] = e
    return out


def fractals(b, lo, hi, k=2):
    """b[lo:hi] 안의 확정 프랙탈 (i+k < hi)."""
    H, L = [], []
    for i in range(max(lo, k), hi - k):
        w = b[i - k:i + k + 1]
        if b[i]["h"] >= max(x["h"] for x in w):
            H.append(b[i]["h"])
        if b[i]["l"] <= min(x["l"] for x in w):
            L.append(b[i]["l"])
    return H, L


def main():
    bars, fund = load()
    idx = {b["t"]: i for i, b in enumerate(bars)}
    A1 = atr_series(bars)
    E20 = ema_series([b["c"] for b in bars])
    # 일봉(UTC)
    days = {}
    for b in bars:
        d = b["t"] - b["t"] % 86400
        days.setdefault(d, []).append(b)
    dkeys = sorted(days)
    dclose = {d: days[d][-1]["c"] for d in dkeys if len(days[d]) == 24}

    def ma(d0, n):
        ks = [d for d in dkeys if d < d0 and d in dclose][-n:]
        return sum(dclose[d] for d in ks) / n if len(ks) == n else None

    ma_cache = {}

    # 결정 시각 목록
    decisions = []
    t0, t1 = bars[0]["t"] + 86400 * 210, bars[-1]["t"]
    day = datetime.fromtimestamp(t0, ET).date()
    while True:
        done = False
        for hh in (8, 12, 16, 20):
            dt = datetime(day.year, day.month, day.day, hh, 30, tzinfo=ET)
            ts = int(dt.timestamp())
            if ts > t1:
                done = True
                break
            decisions.append(ts)
        if done:
            break
        day = datetime.fromordinal(day.toordinal() + 1).date()

    results = {}
    for fee in (0.02, 0.10):
        trades = []
        pos = None  # 열린 포지션
        day_n, day_R = {}, {}
        k = 0
        for di, ts in enumerate(decisions):
            nxt = decisions[di + 1] if di + 1 < len(decisions) else ts + 4 * 3600
            # 마감된 마지막 1H 봉
            last = (ts // 3600) * 3600 - 3600
            if last not in idx:
                continue
            i = idx[last]
            # 포지션 진행 중이면 이번 결정은 신규 없음 (청산은 아래 시뮬에서 처리됨)
            if pos and pos["exit_t"] is not None and pos["exit_t"] < ts:
                pos = None
            if pos:
                continue
            etd = datetime.fromtimestamp(ts, ET).date()
            if day_n.get(etd, 0) >= 2 or day_R.get(etd, 0) <= -2:
                continue
            price, a1, e20 = bars[i]["c"], A1[i], E20[i]
            if not a1 or not e20:
                continue
            d0 = ts - ts % 86400
            if d0 not in ma_cache:
                ma_cache[d0] = (ma(d0, 50), ma(d0, 200))
            m50, m200 = ma_cache[d0]
            if not m50 or not m200:
                continue
            side = 1 if price > m50 and price > m200 else -1 if price < m50 and price < m200 else 0
            if not side:
                continue
            H, L = fractals(bars, i - 47, i + 1)
            cands = []
            # S1-A: 되돌림 쪽 레벨 (숏=위, 롱=아래)
            pull = (H + [e20]) if side < 0 else (L + [e20])
            for lv in pull:
                dist = (lv - price) * (-side)  # 숏이면 lv>price 양수... side=-1 → (lv-price)
                dist = (lv - price) if side < 0 else (price - lv)
                if 0.3 * a1 <= dist <= 3 * a1:
                    cands.append(("S1-A", lv))
            # S1-B: 최근 3개 종가가 레벨을 추세 방향으로 돌파
            for lv in (L if side < 0 else H):
                closes = [bars[j]["c"] for j in range(i - 2, i + 1)]
                prev = bars[i - 3]["c"]
                broke = (prev > lv and min(closes) < lv) if side < 0 else (prev < lv and max(closes) > lv)
                still = (price < lv) if side < 0 else (price > lv)
                if broke and still and abs(price - lv) >= 0.1 * a1:
                    cands.append(("S1-B", lv))
            best = None
            for name, entry in cands:
                # SL: 진입가 너머 가장 가까운 프랙탈 + 0.3ATR
                beyond = [x for x in (H if side < 0 else L) if (x > entry if side < 0 else x < entry)]
                if beyond:
                    s = min(beyond) if side < 0 else max(beyond)
                    sl = s + 0.3 * a1 if side < 0 else s - 0.3 * a1
                else:
                    sl = entry + a1 if side < 0 else entry - a1
                mind = max(entry * 0.01, a1)
                if abs(sl - entry) < mind:
                    sl = entry + mind if side < 0 else entry - mind
                slp = abs(sl - entry) / entry * 100
                if slp > 2.5:
                    continue
                # TP: 목표 방향 첫 구조(현재가 너머 포함), ≥1%
                tgt_pool = (L + [e20]) if side < 0 else (H + [e20])
                tgts = []
                for x in tgt_pool:
                    tp = x + 0.1 * a1 if side < 0 else x - 0.1 * a1
                    tpp = (entry - tp) / entry * 100 if side < 0 else (tp - entry) / entry * 100
                    if tpp >= 1.0:
                        tgts.append((tpp, tp))
                if not tgts:
                    continue
                tpp, tp = min(tgts)
                eff = slp + fee + 0.1
                rr = (tpp - fee) / eff
                if rr < 1.5:
                    continue
                if best is None or rr > best["rr"]:
                    best = {"name": name, "entry": entry, "sl": sl, "tp": tp, "slp": slp, "tpp": tpp, "rr": rr}
            if not best:
                continue
            # 체결 시뮬
            start = (ts // 3600 + 1) * 3600
            j = idx.get(start)
            if j is None:
                continue
            fill = None
            while j < len(bars) and bars[j]["t"] < nxt:
                b = bars[j]
                if (side < 0 and b["h"] >= best["entry"]) or (side > 0 and b["l"] <= best["entry"]):
                    fill = j
                    break
                # 진입 전 TP 쪽으로 TP 거리 절반 넘게 이탈 → 취소
                half = best["entry"] + (best["tp"] - best["entry"]) * 0.5
                if (side < 0 and b["l"] <= half) or (side > 0 and b["h"] >= half):
                    break
                j += 1
            if fill is None:
                continue
            e, sl, tp, slp = best["entry"], best["sl"], best["tp"], best["slp"]
            ft = bars[fill]["t"]
            exit_R, exit_t, why = None, None, None
            fsum = 0.0
            for m in range(fill, len(bars)):
                b = bars[m]
                if m > fill:
                    fsum += fund.get(b["t"], 0.0) * side  # 롱이 양(+) 펀딩을 냄
                hit_sl = (b["h"] >= sl) if side < 0 else (b["l"] <= sl)
                hit_tp = (b["l"] <= tp) if side < 0 else (b["h"] >= tp)
                if hit_sl:
                    exit_R, why = -(slp + fee + 0.1) / slp, "SL"
                elif m > fill and hit_tp:
                    exit_R, why = (best["tpp"] - fee) / slp, "TP"
                elif b["t"] + 3600 - ft >= 36 * 3600:
                    pnl = (b["c"] - e) / e * 100 * side
                    exit_R, why = (pnl - fee) / slp, "시간"
                if exit_R is not None:
                    exit_t = b["t"] + 3600
                    exit_R -= fsum / slp
                    break
            if exit_R is None:
                continue
            etd2 = datetime.fromtimestamp(ft, ET).date()
            day_n[etd2] = day_n.get(etd2, 0) + 1
            xd = datetime.fromtimestamp(exit_t, ET).date()
            day_R[xd] = day_R.get(xd, 0) + exit_R
            pos = {"exit_t": exit_t}
            trades.append({"t": ft, "exit_t": exit_t, "setup": best["name"], "side": side, "R": exit_R,
                           "why": why, "rr": best["rr"], "slp": slp})
        results[fee] = trades
    return results, bars


def h3(bars, fund):
    """H3: 4H 종가 > 직전 120봉 최고(롱)/< 최저(숏), 일봉 MA200 순방향, 다음 1H 시가 진입,
    SL 2×ATR4(≤12%), 트레일링 최고 4H 종가 − 3×ATR4, 14일 만기. 왕복 수수료 0.02, SL 슬리피지 0.1."""
    b4 = []
    for i in range(0, len(bars) - 3):
        if bars[i]["t"] % 14400 == 0 and i + 3 < len(bars) and bars[i + 3]["t"] == bars[i]["t"] + 3 * 3600:
            g = bars[i:i + 4]
            b4.append({"t": g[0]["t"], "o": g[0]["o"], "h": max(x["h"] for x in g), "l": min(x["l"] for x in g),
                       "c": g[-1]["c"], "end_i": i + 3})
    A4 = atr_series(b4)
    days = {}
    for b in bars:
        days.setdefault(b["t"] - b["t"] % 86400, []).append(b["c"])
    dk = sorted(days)
    dc = [(d, days[d][-1]) for d in dk if len(days[d]) == 24]
    trades, k = [], 120
    busy_until = 0
    for i in range(k, len(b4) - 1):
        if b4[i]["t"] < busy_until or not A4[i]:
            continue
        hi = max(x["h"] for x in b4[i - k:i])
        lo = min(x["l"] for x in b4[i - k:i])
        c = b4[i]["c"]
        side = 1 if c > hi else -1 if c < lo else 0
        if not side:
            continue
        d0 = b4[i]["t"] - b4[i]["t"] % 86400
        ks = [v for d, v in dc if d < d0][-200:]
        if len(ks) < 200:
            continue
        m200 = sum(ks) / 200
        if (side > 0 and c < m200) or (side < 0 and c > m200):
            continue
        ei = b4[i]["end_i"] + 1
        e = bars[ei]["o"]
        a = A4[i]
        sl = e - 2 * a * side
        slp = abs(e - sl) / e * 100
        if slp > 12:
            continue
        best = c
        fsum = 0
        R = None
        for j in range(i + 1, len(b4)):
            bb = b4[j]
            for m in range(bb["end_i"] - 3, bb["end_i"] + 1):
                fsum += fund.get(bars[m]["t"], 0.0) * side
            if (side > 0 and bb["l"] <= sl) or (side < 0 and bb["h"] >= sl):
                R = ((sl - e) / e * 100 * side - 0.02 - 0.1) / slp
            elif bb["t"] + 14400 - bars[ei]["t"] >= 14 * 86400:
                R = ((bb["c"] - e) / e * 100 * side - 0.02) / slp
            if R is not None:
                R -= fsum / slp
                trades.append({"t": bars[ei]["t"], "exit_t": bb["t"] + 14400, "side": side, "R": R, "slp": slp})
                busy_until = bb["t"] + 14400
                break
            best = max(best, bb["c"]) if side > 0 else min(best, bb["c"])
            a_now = A4[j] or a
            nsl = best - 3 * a_now * side
            sl = max(sl, nsl) if side > 0 else min(sl, nsl)
    return trades


if __name__ == "__main__":
    import json
    res, bars = main()
    _, fund = load()
    h = h3(bars, fund)
    json.dump({"s1": {str(k): v for k, v in res.items()}, "h3": h}, open("/home/claude/bt/result.json", "w"))
    print("done", {k: len(v) for k, v in res.items()}, "h3", len(h))
