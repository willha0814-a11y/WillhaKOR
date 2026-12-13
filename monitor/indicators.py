"""계산 로직 (외부 호출 없음, 테스트 가능)."""
from datetime import datetime, timezone


def resample(c1h, hours=4, now_s=None):
    """1H → nH 봉 (UTC 0·4·8… 기준). 마지막 봉이 진행 중이면 done=False."""
    span = hours * 3600
    bars = {}
    for c in c1h:
        k = c["t"] - c["t"] % span
        b = bars.get(k)
        if b is None:
            bars[k] = {"t": k, "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": c["v"], "n": 1}
        else:
            b["h"] = max(b["h"], c["h"])
            b["l"] = min(b["l"], c["l"])
            b["c"] = c["c"]
            b["v"] += c["v"]
            b["n"] += 1
    out = [bars[k] for k in sorted(bars)]
    for b in out:
        b["done"] = now_s is None or now_s >= b["t"] + span
    return out


def resample_minutes(c, minutes, now_s=None):
    span = minutes * 60
    tmp = [dict(x) for x in c]
    bars = {}
    for x in tmp:
        k = x["t"] - x["t"] % span
        b = bars.get(k)
        if b is None:
            bars[k] = {"t": k, "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"], "v": x["v"]}
        else:
            b["h"], b["l"], b["c"] = max(b["h"], x["h"]), min(b["l"], x["l"]), x["c"]
            b["v"] += x["v"]
    out = [bars[k] for k in sorted(bars)]
    for b in out:
        b["done"] = now_s is None or now_s >= b["t"] + span
    return out


def atr(bars, period=14):
    """Wilder ATR, 완성봉만 사용."""
    done = [b for b in bars if b.get("done", True)]
    if len(done) < period + 1:
        return None
    a = None
    for i in range(1, len(done)):
        pc = done[i - 1]["c"]
        b = done[i]
        tr = max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc))
        if i <= period:
            a = tr if a is None else a + tr
            if i == period:
                a = a / period
        else:
            a = a + (tr - a) / period
    return a


def sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def swing_levels(bars4, atr4, price, k=1):
    """4H 프랙탈 고·저점을 0.3×ATR 안에서 묶어 레벨로. 반환: 위/아래 가까운 순."""
    done = [b for b in bars4 if b.get("done", True)]
    pts = []
    for i in range(k, len(done) - k):
        b = done[i]
        if all(b["h"] >= done[j]["h"] for j in range(i - k, i + k + 1)):
            pts.append(("H", b["h"], b["t"]))
        if all(b["l"] <= done[j]["l"] for j in range(i - k, i + k + 1)):
            pts.append(("L", b["l"], b["t"]))
    # 아직 확정 안 된 최근 봉들의 고·저도 포함
    for b in done[-k:] + [b for b in bars4 if not b.get("done", True)]:
        pts.append(("H", b["h"], b["t"]))
        pts.append(("L", b["l"], b["t"]))
    tol = 0.3 * atr4 if atr4 else price * 0.005
    pts.sort(key=lambda p: p[1])
    clusters = []
    for p in pts:
        # 묶음의 첫(최저) 가격 기준으로 0.3×ATR 안만 묶는다 — 직전 점 기준(연쇄)으로 묶으면
        # 횡보 구간 고·저점이 줄줄이 이어져 2×ATR 넘는 넓은 묶음이 생긴다(12/12 46.0~48.3k)
        if clusters and p[1] - clusters[-1]["prices"][0] <= tol:
            clusters[-1]["prices"].append(p[1])
            clusters[-1]["times"].append(p[2])
            clusters[-1]["kinds"].add(p[0])
        else:
            clusters.append({"prices": [p[1]], "times": [p[2]], "kinds": {p[0]}})
    levels = []
    for c in clusters:
        lv = sum(c["prices"]) / len(c["prices"])
        levels.append(
            {
                "price": round(lv),
                "low": round(min(c["prices"])),
                "high": round(max(c["prices"])),
                "touches": len(c["prices"]),
                "kinds": "".join(sorted(c["kinds"])),
                "last": max(c["times"]),
                "round": abs(lv - round(lv / 1000) * 1000) <= min(tol / 3, price * 0.004),
            }
        )
    above = sorted([l for l in levels if l["price"] > price], key=lambda l: l["price"])[:5]
    below = sorted([l for l in levels if l["price"] <= price], key=lambda l: -l["price"])[:5]
    return above, below


def funding_bucket(f, q):
    if f <= q["p1"]:
        return "≤p1"
    if f <= q["p5"]:
        return "≤p5"
    if f <= q["p10"]:
        return "≤p10"
    if f >= q["p99"]:
        return "≥p99"
    if f >= q["p95"]:
        return "≥p95"
    if f >= q["p90"]:
        return "≥p90"
    return "중간"


def oi_type(price_chg, oi_chg):
    if price_chg is None or oi_chg is None:
        return "비교 불가"
    return f"가격{'↑' if price_chg >= 0 else '↓'}OI{'↑' if oi_chg >= 0 else '↓'}"


MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def parse_option(name):
    """BTC-11DEC26-50000-P → (expiry_ts, strike, 'P')"""
    try:
        _, d, strike, kind = name.split("-")
        day = int(d[:-5])
        mon = MONTHS[d[-5:-2]]
        yr = 2000 + int(d[-2:])
        ts = int(datetime(yr, mon, day, 8, tzinfo=timezone.utc).timestamp())
        return ts, float(strike), kind
    except Exception:  # noqa: BLE001
        return None


def option_walls(opts, price, now_s, days=21, rng=25, top=3):
    lo, hi = price * (1 - rng / 100), price * (1 + rng / 100)
    agg, by_exp = {}, {}
    for o in opts:
        p = parse_option(o["name"])
        if not p:
            continue
        exp, strike, kind = p
        if exp < now_s or exp > now_s + days * 86400:
            continue
        by_exp[exp] = by_exp.get(exp, 0) + o["oi"]
        if not (lo <= strike <= hi):
            continue
        key = (kind, strike)
        a = agg.setdefault(key, {"oi": 0.0, "exp": {}})
        a["oi"] += o["oi"]
        a["exp"][exp] = a["exp"].get(exp, 0) + o["oi"]

    def fmt(kind):
        rows = sorted([(k[1], v) for k, v in agg.items() if k[0] == kind], key=lambda x: -x[1]["oi"])[:top]
        res = []
        for strike, v in rows:
            main_exp = max(v["exp"], key=v["exp"].get)
            res.append({
                "strike": int(strike),
                "oi": round(v["oi"]),
                "main_expiry": datetime.fromtimestamp(main_exp, timezone.utc).strftime("%m/%d"),
            })
        return res

    big = max(by_exp, key=by_exp.get) if by_exp else None
    return {
        "puts": fmt("P"),
        "calls": fmt("C"),
        "biggest_expiry": datetime.fromtimestamp(big, timezone.utc).strftime("%m/%d") if big else None,
        "biggest_expiry_oi": round(by_exp[big]) if big else None,
    }
