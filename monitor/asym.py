"""비대칭 카드(위·아래 이동 크기)와 재량 크기 판단 채점.

- build: 3년 1H 봉 CSV(backtest-data 브랜치 backtest/data/coinbase_1h.csv) → data/asym_stats.json
  국면(MA200 위·아래 × ATR 수축 여부)별, 설계(2025-07 이전)·확인 구간별 72시간 최대 상승·하락(4H ATR 배) 분포
- card: 현재 국면 판정 + 해당 국면 분포 + 옵션 3일 1σ + (선택) TP 거리의 도달 확률
- score: 진입 시각·가격·ATR → 이후 72시간 최대 상승·하락(ATR 배), 1H 봉(output/bars_1h.json) 기준
"""
import argparse
import bisect
import json
import math
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from monitor import calc

ET = ZoneInfo("America/New_York")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATS = os.path.join(ROOT, "data", "asym_stats.json")
SPLIT = int(datetime(2025, 7, 1, tzinfo=ET).timestamp())
HOURS = 72
CONTRACT = 0.8
QS = (0.25, 0.5, 0.75, 0.9)


def load_csv(path):
    out = []
    with open(path) as f:
        next(f)
        for line in f:
            t, o, h, l, c, v = line.strip().split(",")[:6]
            out.append({"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v)})
    out.sort(key=lambda b: b["t"])
    return out


def to_4h(bars1h):
    """1H → ET 23·03·07·11·15·19시 시작 4H 봉(시작 시각 t)."""
    out, cur = [], None
    for b in bars1h:
        h = datetime.fromtimestamp(b["t"], ET).hour
        key = b["t"] - ((h - 3) % 4) * 3600
        if cur and cur["t"] == key:
            cur["h"] = max(cur["h"], b["h"]); cur["l"] = min(cur["l"], b["l"]); cur["c"] = b["c"]; cur["n"] += 1
        else:
            cur = {"t": key, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "n": 1}
            out.append(cur)
    return [b for b in out if b["n"] == 4]


def daily_ma200(bars1h):
    """ET 날짜별 종가 → 각 날짜에 쓸 MA200(전날까지 200일) 사전."""
    closes = {}
    for b in bars1h:
        closes[datetime.fromtimestamp(b["t"], ET).date()] = b["c"]
    days = sorted(closes)
    ma, win = {}, []
    for d in days:
        if len(win) >= 200:
            ma[d] = sum(win[-200:]) / 200
        win.append(closes[d])
    return ma


def excursions(bars1h, start_t, entry, atr, hours=HOURS):
    """start_t 이후 hours개 1H 봉의 최대 상승·하락(ATR 배). 봉이 모자라면 done False."""
    ts = [b["t"] for b in bars1h]
    i = bisect.bisect_left(ts, start_t)
    seg = bars1h[i:i + hours]
    if not seg:
        return {"up": 0.0, "dn": 0.0, "bars": 0, "done": False}
    up = (max(b["h"] for b in seg) - entry) / atr
    dn = (entry - min(b["l"] for b in seg)) / atr
    return {"up": round(max(up, 0.0), 2), "dn": round(max(dn, 0.0), 2), "bars": len(seg), "done": len(seg) >= hours}


def states(bars1h):
    b4 = to_4h(bars1h)
    atrs = calc.atr_series(b4)
    ma = daily_ma200(bars1h)
    rows = []
    for i, b in enumerate(b4):
        if i < 20 or atrs[i] is None or atrs[i - 20] is None:
            continue
        close_t = b["t"] + 4 * 3600
        m = ma.get(datetime.fromtimestamp(close_t, ET).date())
        if m is None:
            continue
        ex = excursions(bars1h, close_t, b["c"], atrs[i])
        if not ex["done"]:
            continue
        rows.append({"t": close_t, "below": b["c"] < m, "contract": atrs[i] / atrs[i - 20] < CONTRACT,
                     "up": ex["up"], "dn": ex["dn"]})
    return rows


def quant(xs, q):
    s = sorted(xs)
    if not s:
        return None
    k = (len(s) - 1) * q
    f = math.floor(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 2)


def summarize(rows):
    out = {}
    for below in (True, False):
        for con in (True, False):
            key = f"{'below' if below else 'above'}_{'contract' if con else 'normal'}"
            out[key] = {}
            for half, cond in (("설계", lambda t: t < SPLIT), ("확인", lambda t: t >= SPLIT)):
                g = [r for r in rows if r["below"] == below and r["contract"] == con and cond(r["t"])]
                ups, dns = [r["up"] for r in g], [r["dn"] for r in g]
                out[key][half] = {
                    "n": len(g),
                    "up_q": [quant(ups, q) for q in QS], "dn_q": [quant(dns, q) for q in QS],
                    "up_sorted": sorted(round(x, 2) for x in ups), "dn_sorted": sorted(round(x, 2) for x in dns),
                }
    return out


def p_reach(sorted_xs, x):
    """72시간 안에 x ATR 이상 간 비율."""
    if not sorted_xs:
        return None
    return round(1 - bisect.bisect_left(sorted_xs, x) / len(sorted_xs), 3)


def regime(price, ma200, bars4, now=None):
    now = time.time() if now is None else now
    done = [b for b in bars4 if b.get("done", True) and b["t"] + 4 * 3600 <= now]
    atrs = calc.atr_series(done)
    a, a20 = atrs[-1], atrs[-21] if len(atrs) > 20 else None
    ratio = round(a / a20, 2) if a and a20 else None
    return {"below": price < ma200, "ratio": ratio, "contract": ratio is not None and ratio < CONTRACT,
            "atr": a}


def card(stats, reg, price, atr, dvol=None, tp=None):
    key = f"{'below' if reg['below'] else 'above'}_{'contract' if reg['contract'] else 'normal'}"
    s = stats[key]
    out = {"regime": key, "ratio": reg["ratio"], "halves": {}}
    for half, v in s.items():
        h = {"n": v["n"], "up_q": v["up_q"], "dn_q": v["dn_q"],
             "p_up3": p_reach(v["up_sorted"], 3), "p_dn3": p_reach(v["dn_sorted"], 3)}
        if tp:
            side, dist = tp
            h["p_tp"] = p_reach(v["up_sorted"] if side == "롱" else v["dn_sorted"], dist)
        out["halves"][half] = h
    if dvol:
        sig = dvol / 100 * math.sqrt(3 / 365)
        out["opt3d"] = {"sigma_pct": round(sig * 100, 2), "up": round(price * (1 + sig)), "dn": round(price * (1 - sig)),
                        "atr_x": round(price * sig / atr, 1)}
    return out


def fmt_card(c):
    L = [f"국면 {c['regime']} · ATR 비 {c['ratio']}"]
    for half, h in c["halves"].items():
        line = (f"- {half} n{h['n']}: 상승 분위(25/50/75/90) {h['up_q']} · 하락 {h['dn_q']} · "
                f"3ATR 이상 상승 {h['p_up3']:.0%} / 하락 {h['p_dn3']:.0%}")
        if "p_tp" in h:
            line += f" · TP 거리 도달 {h['p_tp']:.0%}"
        L.append(line)
    if c.get("opt3d"):
        o = c["opt3d"]
        L.append(f"- 옵션 3일 1σ ±{o['sigma_pct']}% ({o['dn']:,}~{o['up']:,}, ±{o['atr_x']} ATR)")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="monitor.asym")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("csv")
    c = sub.add_parser("card"); c.add_argument("--tp-side"); c.add_argument("--tp-atr", type=float); c.add_argument("--json", action="store_true")
    s = sub.add_parser("score"); s.add_argument("--entry-time", required=True); s.add_argument("--price", type=float, required=True)
    s.add_argument("--atr", type=float, required=True); s.add_argument("--hours", type=int, default=HOURS)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        st = summarize(states(load_csv(a.csv)))
        with open(STATS, "w") as f:
            json.dump(st, f, ensure_ascii=False)
        print({k: {h: v["n"] for h, v in d.items()} for k, d in st.items()})
        return
    if a.cmd == "card":
        summ = json.load(open(os.path.join(ROOT, "output", "summary.json")))
        bars4 = json.load(open(os.path.join(ROOT, "output", "bars_4h.json")))
        reg = regime(summ["price"], summ["daily"]["ma200"], bars4)
        tp = (a.tp_side, a.tp_atr) if a.tp_side and a.tp_atr else None
        out = card(json.load(open(STATS)), reg, summ["price"], summ["atr4"], summ.get("dvol"), tp)
        print(json.dumps(out, ensure_ascii=False) if a.json else fmt_card(out))
        return
    bars1 = json.load(open(os.path.join(ROOT, "output", "bars_1h.json")))
    t = int(datetime.strptime(a.entry_time, "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp())
    print(json.dumps(excursions(bars1, t, a.price, a.atr, a.hours), ensure_ascii=False))


if __name__ == "__main__":
    main()
