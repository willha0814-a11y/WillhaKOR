"""단기 모멘텀(S2) 사전 등록 백테스트 (2026-12-06, 결과 보기 전 고정).

본안(main):
- 결정 시각 ET 08:30·12:30·16:30·20:30, 마감된 1H 봉만 사용
- 방향: 일봉(UTC) MA50·MA200 둘 다 위 = 롱만 / 둘 다 아래 = 숏만
- 신호: 직전 결정 이후(최근 4개 1H 봉) 마감된 1H 종가가 그 봉 직전 24개 1H 봉 최고가(롱)/최저가(숏)를 돌파,
  결정 시점 종가가 아직 돌파 레벨 너머이고 레벨에서 1×ATR4H 이내(추격 한계)
- 진입: 결정 시각 다음 정시 1H 시가, 시장가(진입 슬리피지 0.05%)
- SL = 진입 ∓ max(2%, 1×ATR4H), 6% 초과면 건너뜀. TP 없음
- 트레일링: 결정 시각마다만 갱신(사용자가 앱 SL 수정) = 진입 후 최고(최저) 1H 종가 ∓ 1.5×ATR4H(진입 시 값), 유리한 쪽만
- 최장 보유 36시간: 경과 후 첫 결정 시각 다음 봉 시가 청산
- 1회 위험 0.5%(R 단위 집계), 포지션 1개, 하루(ET) 신규 2건, 하루 −2R 도달 시 그날 중지
- 비용: 왕복 수수료 0.02%/0.10%, SL 슬리피지 0.1%, 진입 0.05%, Deribit 펀딩 실제값
- 같은 봉 판정: SL만(TP 없음)
민감도(결과로 고르지 않음, 견고성 확인용): 돌파 기간 24/48봉 × 트레일링 1.0/1.5/2.0×ATR4H × 보유 36/72시간
"""
import csv
import itertools
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
RT = True
D = sys.argv[1]


def load():
    bars = []
    with open(f"{D}/coinbase_1h.csv") as f:
        for r in csv.DictReader(f):
            bars.append({k: float(r[k]) for k in "ohlc"} | {"t": int(r["t"])})
    fund = {}
    with open(f"{D}/deribit_funding_1h.csv") as f:
        for r in csv.DictReader(f):
            fund[int(r["t"])] = float(r["interest_8h"]) / 8 * 100
    return bars, fund


def atr_list(b, n=14):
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


def prep(bars):
    idx = {b["t"]: i for i, b in enumerate(bars)}
    # 4H 봉(UTC 4시간 경계)과 각 1H 시점에서 마지막 마감 4H ATR
    b4, end_t = [], []
    for i in range(len(bars) - 3):
        if bars[i]["t"] % 14400 == 0 and bars[i + 3]["t"] == bars[i]["t"] + 10800:
            g = bars[i:i + 4]
            b4.append({"h": max(x["h"] for x in g), "l": min(x["l"] for x in g), "c": g[-1]["c"]})
            end_t.append(bars[i]["t"] + 14400)
    a4 = atr_list(b4)
    atr4_at = {}
    j = -1
    for b in bars:
        while j + 1 < len(end_t) and end_t[j + 1] <= b["t"] + 3600:
            j += 1
        atr4_at[b["t"]] = a4[j] if j >= 0 else None
    days = {}
    for b in bars:
        days.setdefault(b["t"] - b["t"] % 86400, []).append(b["c"])
    dk = sorted(d for d in days if len(days[d]) == 24)
    dc = [days[d][-1] for d in dk]
    ma = {}
    for n, d in enumerate(dk):
        ma[d + 86400] = (sum(dc[max(0, n - 49):n + 1]) / 50 if n >= 49 else None,
                         sum(dc[max(0, n - 199):n + 1]) / 200 if n >= 199 else None)
    return idx, atr4_at, ma


def decisions_rt(bars):
    start = bars[0]["t"] + 86400 * 210
    return [b["t"] + 3600 + 60 for b in bars if b["t"] >= start and b["t"] + 7200 <= bars[-1]["t"]]


def decisions(bars):
    out = []
    day = datetime.fromtimestamp(bars[0]["t"] + 86400 * 210, ET).date()
    end = bars[-1]["t"]
    while True:
        for hh in (8, 12, 16, 20):
            ts = int(datetime(day.year, day.month, day.day, hh, 30, tzinfo=ET).timestamp())
            if ts > end - 3600:
                return out
            out.append(ts)
        day = datetime.fromordinal(day.toordinal() + 1).date()


def run(bars, fund, pre, dec, fee, look=24, trail_k=1.5, hold_h=36):
    idx, atr4_at, ma = pre
    trades, pos = [], None
    day_n, day_R = {}, {}
    for di, ts in enumerate(dec):
        last_t = (ts // 3600) * 3600 - 3600
        i = idx.get(last_t)
        nb = idx.get(last_t + (3600 if RT else 7200))  # 실시간: 방금 마감 봉 다음 봉 시가
        if i is None or nb is None:
            continue
        # ---- 보유 관리: 이전 결정 이후 봉들 진행 ----
        if pos:
            # pos["k"]부터 i까지 봉 처리 (SL은 마지막 결정에서 정한 값으로 고정)
            for m in range(pos["k"], i + 1):
                b = bars[m]
                s = pos["side"]
                if m > pos["ei"]:
                    pos["fund"] += fund.get(b["t"], 0.0) * s
                if (s > 0 and b["l"] <= pos["sl"]) or (s < 0 and b["h"] >= pos["sl"]):
                    px = pos["sl"]
                    pnl = (px - pos["e"]) / pos["e"] * 100 * s - fee - 0.1 - 0.05
                    close(trades, pos, pnl, b["t"] + 3600, "SL", day_R)
                    pos = None
                    break
                pos["best"] = max(pos["best"], b["c"]) if s > 0 else min(pos["best"], b["c"])
            if pos:
                pos["k"] = i + 1
                if ts - pos["et"] >= hold_h * 3600:
                    px = bars[nb]["o"]
                    pnl = (px - pos["e"]) / pos["e"] * 100 * pos["side"] - fee - 0.05
                    close(trades, pos, pnl, bars[nb]["t"], "시간", day_R)
                    pos = None
                else:
                    s = pos["side"]
                    nsl = pos["best"] - trail_k * pos["a4"] * s
                    pos["sl"] = max(pos["sl"], nsl) if s > 0 else min(pos["sl"], nsl)
            if pos:
                continue
        etd = datetime.fromtimestamp(ts, ET).date()
        if day_n.get(etd, 0) >= 2 or day_R.get(etd, 0) <= -2:
            continue
        d0 = ts - ts % 86400
        m50, m200 = ma.get(d0, (None, None))
        a4 = atr4_at.get(last_t)
        if not (m50 and m200 and a4) or i < look + 5:
            continue
        price = bars[i]["c"]
        side = 1 if price > m50 and price > m200 else -1 if price < m50 and price < m200 else 0
        if not side:
            continue
        sig = None
        for j in range(i - (3 if not RT else 0), i + 1):
            win = bars[j - look:j]
            lv = max(x["h"] for x in win) if side > 0 else min(x["l"] for x in win)
            if (side > 0 and bars[j]["c"] > lv) or (side < 0 and bars[j]["c"] < lv):
                sig = lv
        if sig is None:
            continue
        if (side > 0 and not (sig < price <= sig + a4)) or (side < 0 and not (sig - a4 <= price < sig)):
            continue
        e = bars[nb]["o"] * (1 + 0.0005 * side)
        dist = max(e * 0.02, a4)
        if dist / e * 100 > 6:
            continue
        sl = e - dist * side
        pos = {"side": side, "e": e, "sl": sl, "slp": dist / e * 100, "best": e, "a4": a4,
               "ei": nb, "k": nb, "et": bars[nb]["t"], "fund": 0.0}
        day_n[etd] = day_n.get(etd, 0) + 1
    return trades


def close(trades, pos, pnl, t, why, day_R):
    R = (pnl - pos["fund"]) / pos["slp"]
    trades.append({"t": pos["et"], "exit_t": t, "side": pos["side"], "R": R, "why": why, "slp": pos["slp"]})
    d = datetime.fromtimestamp(t, ET).date()
    day_R[d] = day_R.get(d, 0) + R


if __name__ == "__main__":
    bars, fund = load()
    pre = prep(bars)
    dec = decisions_rt(bars)
    out = {"main": {str(f): run(bars, fund, pre, dec, f) for f in (0.02, 0.10)}, "grid": {}}
    for look, k, h in itertools.product((24, 48, 120), (1.0, 1.5, 2.0), (36, 72)):
        for f in (0.02, 0.10):
            out["grid"][f"{look}_{k}_{h}_{f}"] = run(bars, fund, pre, dec, f, look, k, h)
    json.dump(out, open("/home/claude/bt/result_s2rt.json", "w"))
    print("main", {k: len(v) for k, v in out["main"].items()})
