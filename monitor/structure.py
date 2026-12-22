"""차트 구조 자동 계산 (모니터가 15분마다 실행, 결과는 summary의 '구조' 부분).

스킬 strategy.md·verify.md 규칙을 그대로 옮긴 것:
- 추세선: 실제 고·저점 2개 좌표로 기울기 → 현재·다음 정기 실행 시각의 가격
- 다이버전스(4H RSI14), 트랩(레벨 꼬리 관통 후 종가 복귀)
- 장애물 강도 점수: 6요소 각 0~2점, 강 ≥8 · 중 4~7 · 약 ≤3, 소진 하향
- 검증 Q·R: 진입 이후 1H 고·저로 유리(Q)·불리(R) 최대 이동 ATR 배수 + SL·TP 첫 도달
판단(셋업 선택·근거 채택)은 Claude가 한다. 여기서는 숫자만 만든다.
"""
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from .calc import atr_series

ET = ZoneInfo("America/New_York")
RUN_TIMES_ET = [(8, 30), (12, 30), (16, 30), (20, 30)]  # 정기 실행 시각


def et(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%m/%d %H:%M")


def next_run_ts(now_s):
    d = datetime.fromtimestamp(now_s, ET)
    for add in range(0, 2):
        day = (d + timedelta(days=add)).date()
        for h, m in RUN_TIMES_ET:
            t = datetime(day.year, day.month, day.day, h, m, tzinfo=ET)
            if t.timestamp() > now_s + 60:
                return int(t.timestamp())
    return now_s + 4 * 3600


def swings(bars, k=2):
    """프랙탈 고·저점: [(i, 'H'|'L', price, t)] (확정된 것만)."""
    out = []
    for i in range(k, len(bars) - k):
        win = bars[i - k:i + k + 1]
        if bars[i]["h"] >= max(b["h"] for b in win):
            out.append((i, "H", bars[i]["h"], bars[i]["t"]))
        if bars[i]["l"] <= min(b["l"] for b in win):
            out.append((i, "L", bars[i]["l"], bars[i]["t"]))
    return out


def rsi_series(closes, n=14):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    g = l = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        g += max(d, 0)
        l += max(-d, 0)
    g, l = g / n, l / n
    out[n] = 100 if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n
        l = (l * (n - 1) + max(-d, 0)) / n
        out[i] = 100 if l == 0 else 100 - 100 / (1 + g / l)
    return out


# ---------------- 추세선 ----------------

def trendline(bars, kind, atr, now_s, run_ts, lookback, k=2):
    """kind 'H' = 저항(고점 연결), 'L' = 지지(저점 연결).

    B = 가장 최근 스윙, A = B 이전 스윙 중 더 극단(저항: 더 높은 고점 / 지지: 더 낮은 저점)인 가장 가까운 것.
    없으면 바로 앞 스윙. 두 점 사이·이후 종가가 선을 0.1×ATR 넘게 넘으면 '돌파됨'(B 이후) 또는 '무효'(A~B 사이).
    """
    if len(bars) < 2 * k + 3 or not atr:
        return None
    base = len(bars) - lookback if len(bars) > lookback else 0
    sw = [s for s in swings(bars, k) if s[1] == kind and s[0] >= base]
    if len(sw) < 2:
        return None
    b = sw[-1]
    s = 1 if kind == "H" else -1  # 저항: 종가가 위로 넘으면 돌파
    tol = 0.1 * atr

    def crosses(a_, b_):
        sl_ = (b_[2] - a_[2]) / (b_[3] - a_[3])
        return any((bars[i]["c"] - (a_[2] + sl_ * (bars[i]["t"] - a_[3]))) * s > tol for i in range(a_[0] + 1, b_[0]))

    better = [x for x in sw[:-1] if (x[2] > b[2] if kind == "H" else x[2] < b[2])]
    # 가까운 것부터, 두 점 사이 종가가 선을 넘지 않는 첫 점을 A로. 없으면 가장 가까운 더 극단 점(또는 바로 앞 스윙)
    a = next((x for x in reversed(better) if not crosses(x, b)), None) or (better[-1] if better else sw[-2])
    (ia, _, pa, ta), (ib, _, pb, tb) = a, b
    slope = (pb - pa) / (tb - ta)  # $/초

    def at(t):
        return pa + slope * (t - ta)

    broken_between = crosses(a, b)
    broken_after = next((bars[i]["t"] for i in range(ib + 1, len(bars))
                         if (bars[i]["c"] - at(bars[i]["t"])) * s > tol), None)
    status = "무효(두 점 사이 관통)" if broken_between else (f"{'돌파됨' if kind == 'H' else '이탈됨'}({et(broken_after)} 봉)" if broken_after else "유효")
    return {
        "kind": "저항" if kind == "H" else "지지",
        "a": {"t": ta, "price": round(pa)}, "b": {"t": tb, "price": round(pb)},
        "slope_per_4h": round(slope * 4 * 3600), "now": round(at(now_s)), "next_run": round(at(run_ts)),
        "next_run_t": run_ts, "status": status,
    }


# ---------------- 다이버전스·트랩 ----------------

def divergence(bars, window=40, k=2, min_rsi_gap=2.0, tf="4H"):
    """일반 다이버전스(가격 신저점·RSI 고저점 / 가격 신고점·RSI 저고점).

    태그(v2, 기록용): zone = RSI 30 이하(강세)·70 이상(약세) 구간에서 생김,
    double = 직전 스윙 쌍도 같은 방향 다이버전스(스윙 3개 연속), age = 마지막 스윙 이후 봉 수.
    """
    rs = rsi_series([b["c"] for b in bars])
    base = len(bars) - window
    out = []
    for kind in ("L", "H"):
        sw = [s for s in swings(bars, k) if s[1] == kind and s[0] >= base and rs[s[0]] is not None]
        if len(sw) < 2:
            continue

        def is_div(a, b):
            (ia, _, pa, _), (ib, _, pb, _) = a, b
            if kind == "L":
                return pb < pa and rs[ib] > rs[ia] + min_rsi_gap
            return pb > pa and rs[ib] < rs[ia] - min_rsi_gap

        a, b = sw[-2], sw[-1]
        if not is_div(a, b):
            continue
        (i1, _, p1, t1), (i2, _, p2, t2) = a, b
        r1, r2 = rs[i1], rs[i2]
        zone = (min(r1, r2) <= 30) if kind == "L" else (max(r1, r2) >= 70)
        double = len(sw) >= 3 and is_div(sw[-3], a)
        out.append({"type": "강세" if kind == "L" else "약세", "tf": tf, "p1": round(p1), "p2": round(p2),
                    "t1": t1, "t2": t2, "rsi1": round(r1, 1), "rsi2": round(r2, 1),
                    "zone": zone, "double": double, "age": len(bars) - 1 - i2})
    return {"items": out, "rsi_now": round(rs[-1], 1) if rs and rs[-1] is not None else None}


def traps(bars, levels, atr, last_n=3):
    """최근 마감 4H last_n개: 레벨을 0.1×ATR 넘게 꼬리로 관통한 뒤 종가가 원래 쪽으로 복귀."""
    if not atr or len(bars) < last_n + 1:
        return []
    out = []
    for j in range(len(bars) - last_n, len(bars)):
        b, prev = bars[j], bars[j - 1]
        for name, lv in levels:
            if prev["c"] < lv and b["h"] > lv + 0.1 * atr and b["c"] < lv:
                out.append({"type": "위 트랩(불트랩)", "level": round(lv), "name": name, "t": b["t"],
                            "wick_atr": round((b["h"] - lv) / atr, 2)})
            if prev["c"] > lv and b["l"] < lv - 0.1 * atr and b["c"] > lv:
                out.append({"type": "아래 트랩(베어트랩)", "level": round(lv), "name": name, "t": b["t"],
                            "wick_atr": round((lv - b["l"]) / atr, 2)})
    return out


# ---------------- 장애물 강도 점수 ----------------

def _tests(bars, lv, tol):
    """레벨 ±tol에 닿은 봉들을 연속 구간으로 묶은 테스트 목록 [(시작 i, 끝 i)]."""
    out, cur = [], None
    for i, b in enumerate(bars):
        hit = b["l"] <= lv + tol and b["h"] >= lv - tol
        if hit and cur is None:
            cur = [i, i]
        elif hit:
            cur[1] = i
        elif cur is not None:
            out.append(tuple(cur))
            cur = None
    if cur is not None:
        out.append(tuple(cur))
    return out


def obstacle_score(bars, level, atr, atrs, vol_med, daily_pts, box, react_bars=6):
    lv, tol = level["price"], 0.3 * atr
    tests = _tests(bars, lv, tol)
    reactions = []  # (테스트 끝 i, 크기 ATR배)
    for s, e in tests:
        if s == 0:
            continue
        side = 1 if bars[s - 1]["c"] > lv else -1  # 접근한 쪽(위에서 내려옴 = +1)
        after = bars[e + 1:e + 1 + react_bars]
        if not after:
            continue
        a = atrs[e] or atr
        move = (max(b["h"] for b in after) - lv) if side > 0 else (lv - min(b["l"] for b in after))
        size = move / a
        back = (after[0]["c"] - lv) * side > 0 or (bars[e]["c"] - lv) * side > 0
        if back and size >= 0.3:
            reactions.append((e, size))
    n_react = len(reactions)
    max_size = max((r[1] for r in reactions), default=0)
    width = (level["high"] - level["low"]) / atr
    on_daily = any(abs(p - lv) <= tol for p in daily_pts) or any(
        x is not None and abs(x - lv) <= tol for x in box)
    vols = [bars[i]["v"] for s, e in tests for i in range(s, e + 1)]
    vol_x = (max(vols) / vol_med) if vols and vol_med else 0
    n_tests = len(tests)
    # 꼬리 관통: 테스트 중 어떤 봉이 접근한 반대쪽으로 tol 넘게 뚫고 나간 적이 있으면 소진(0점)
    pierced = False
    for s, e in tests:
        if s == 0:
            continue
        side = 1 if bars[s - 1]["c"] > lv else -1
        for b in bars[s:e + 1]:
            if (side > 0 and b["l"] < lv - tol) or (side < 0 and b["h"] > lv + tol):
                pierced = True
    pts = {
        "반응": 0 if n_react == 0 else 1 if n_react == 1 else 2,
        "크기": 0 if max_size < 0.5 else 1 if max_size < 1 else 2,
        "두께": 0 if width < 0.1 else 1 if width < 0.3 else 2,
        "TF": 2 if on_daily else 1,
        "거래량": 0 if vol_x < 1 else 1 if vol_x < 2 else 2,
        "소진": 0 if (n_tests >= 3 or pierced) else 1 if n_tests == 2 else 2,
    }
    score = sum(pts.values())
    grade = "강" if score >= 8 else "중" if score >= 4 else "약"
    big = [r[0] for r in reactions if r[1] >= 0.5]
    after_big = sum(1 for s, _ in tests if big and s > big[-1])
    note = ""
    if after_big >= 3:
        orig = grade
        grade = {"강": "중", "중": "약", "약": "약"}[grade]
        note = f"소진 하향(원래 {orig})"
    return {"price": lv, "score": score, "grade": grade, "pts": pts, "tests": n_tests, "pierced": pierced,
            "reactions": n_react, "max_react_atr": round(max_size, 2), "vol_x": round(vol_x, 2), "note": note}


# ---------------- 삼각수렴 후보·피보나치 (v2, 기록·후보 표시용) ----------------

def triangle(trend4h, bars, atr, price):
    """4H 저항선 하락 + 지지선 상승 + 둘 다 유효 + 현재가가 두 선 사이 + 거래량 감소 → 삼각수렴 후보.

    트리거 = 두 번째 고점(저항선 B) 위 / 두 번째 저점(지지선 B) 아래 4H 종가, 목표 = 입구 크기(1:1).
    판정·진입은 분석이 한다(후보 표시만).
    """
    res = next((t for t in trend4h if t["kind"] == "저항"), None)
    sup = next((t for t in trend4h if t["kind"] == "지지"), None)
    if not (res and sup and atr) or res["status"] != "유효" or sup["status"] != "유효":
        return None
    if not (res["slope_per_4h"] < 0 < sup["slope_per_4h"]):
        return None

    def line(t, x):
        a, b = t["a"], t["b"]
        return a["price"] + (b["price"] - a["price"]) * (x - a["t"]) / (b["t"] - a["t"])

    if not (sup["now"] < price < res["now"]):
        return None
    start = min(res["a"]["t"], sup["a"]["t"])
    seg = [b for b in bars if b["t"] >= start]
    if len(seg) < 8:
        return None
    half = len(seg) // 2
    v1 = sum(b["v"] for b in seg[:half]) / half
    v2 = sum(b["v"] for b in seg[half:]) / (len(seg) - half)
    entrance = line(res, start) - line(sup, start)
    ds = (res["slope_per_4h"] - sup["slope_per_4h"]) / (4 * 3600)  # 폭이 줄어드는 속도($/초, 음수)
    apex = int(start + entrance / -ds) if ds < 0 else None
    up, dn = res["b"]["price"], sup["b"]["price"]
    return {
        "start_t": start, "entrance": round(entrance), "entrance_atr": round(entrance / atr, 1),
        "vol_ratio": round(v2 / v1, 2) if v1 else None, "vol_down": bool(v1 and v2 < 0.85 * v1),
        "trigger_up": up, "target_up": round(up + entrance), "trigger_dn": dn, "target_dn": round(dn - entrance),
        "apex_t": apex, "width_now": res["now"] - sup["now"],
    }


def fib_levels(bars, atr, levels, lookback=120, ratios=(0.382, 0.5, 0.618)):
    """20일(4H 120봉) 최고·최저를 한 파동으로 보고 되돌림 레벨. 최근 2봉 안에 극값이면 '파동 미확정'."""
    seg = bars[-lookback:]
    if len(seg) < 20 or not atr:
        return None
    ih = max(range(len(seg)), key=lambda i: seg[i]["h"])
    il = min(range(len(seg)), key=lambda i: seg[i]["l"])
    hi, lo = seg[ih]["h"], seg[il]["l"]
    down = il > ih  # 고점 뒤에 저점 = 하락 파동 → 위로 되돌림
    last_ext = max(ih, il)
    out = []
    for r in ratios:
        p = lo + (hi - lo) * r if down else hi - (hi - lo) * r
        near = [lv for lv in levels if abs(lv - p) <= 0.3 * atr]
        out.append({"ratio": r, "price": round(p), "confluence": [round(x) for x in near]})
    return {"wave": "하락" if down else "상승", "hi": round(hi), "lo": round(lo), "hi_t": seg[ih]["t"],
            "lo_t": seg[il]["t"], "confirmed": last_ext < len(seg) - 2, "levels": out}


# ---------------- 종합 ----------------

def compute(done4, cd, atr4, price, now_s, above, below, daily, c1h=None):
    """모니터에서 호출. done4 = 마감 4H 봉, cd = 일봉(마지막은 진행 중일 수 있음)."""
    out = {"ok": False}
    if not atr4 or len(done4) < 30:
        out["error"] = "4H 봉 부족"
        return out
    run_ts = next_run_ts(now_s)
    today0 = now_s - now_s % 86400
    dly = [c for c in cd if c["t"] < today0]
    atr_d = None
    if len(dly) > 15:
        atr_d = atr_series(dly)[-1]
    out["trend_4h"] = [x for x in (trendline(done4, "H", atr4, now_s, run_ts, 90),
                                   trendline(done4, "L", atr4, now_s, run_ts, 90)) if x]
    out["trend_1d"] = [x for x in (trendline(dly, "H", atr_d, now_s, run_ts, 120, k=3),
                                   trendline(dly, "L", atr_d, now_s, run_ts, 120, k=3)) if x] if atr_d else []
    out["divergence_4h"] = divergence(done4)
    h1 = [c for c in (c1h or []) if c["t"] + 3600 <= now_s]
    out["divergence_1h"] = divergence(h1, window=60, tf="1H") if len(h1) > 30 else {"items": [], "rsi_now": None}
    out["divergence_1d"] = divergence(dly, window=60, tf="일봉") if len(dly) > 30 else {"items": [], "rsi_now": None}
    lv = [("요약 레벨", l["price"]) for l in (above[:3] + below[:3])]
    if daily.get("box_low"):
        lv += [("박스 하단", daily["box_low"]), ("박스 상단", daily["box_high"])]
    out["traps"] = traps(done4, lv, atr4)
    atrs = atr_series(done4)
    vol_med = median(b["v"] for b in done4[-120:])
    daily_pts = [s[2] for s in swings(dly[-120:], 2)] if dly else []
    box = (daily.get("box_low"), daily.get("box_high"))
    out["obstacles_above"] = [obstacle_score(done4, l, atr4, atrs, vol_med, daily_pts, box) for l in above[:3]]
    out["obstacles_below"] = [obstacle_score(done4, l, atr4, atrs, vol_med, daily_pts, box) for l in below[:3]]
    out["vol_median_4h"] = round(vol_med, 1)
    out["triangle"] = triangle(out["trend_4h"], done4, atr4, price)
    out["fib"] = fib_levels(done4, atr4, [l["price"] for l in above + below])
    out["next_run_et"] = et(run_ts)
    out["ok"] = True
    return out


def render(st, price, atr4):
    if not st or not st.get("ok"):
        return ["## 구조 (자동 계산)", f"- 계산 불가: {(st or {}).get('error', '알 수 없음')}"]
    L = [f"## 구조 (자동 계산 · 다음 정기 실행 {st['next_run_et']} ET 기준)"]
    for tf, key in (("4H", "trend_4h"), ("일봉", "trend_1d")):
        for t in st.get(key, []):
            L.append(f"- {tf} {t['kind']} 추세선: {et(t['a']['t'])} {t['a']['price']:,} → {et(t['b']['t'])} {t['b']['price']:,}"
                     f" · 4h당 {t['slope_per_4h']:+,} · 현재 {t['now']:,}({(t['now'] - price) / atr4:+.1f}×ATR)"
                     f" · 다음 실행 {t['next_run']:,} · {t['status']}")
        if not st.get(key):
            L.append(f"- {tf} 추세선: 스윙 부족")
    for key, tf in (("divergence_4h", "4H"), ("divergence_1h", "1H"), ("divergence_1d", "일봉")):
        dv = st.get(key)
        if dv is None:
            continue
        tags = lambda d: ("·RSI극단" if d.get("zone") else "") + ("·더블" if d.get("double") else "")
        L.append(f"- {tf} 다이버전스(RSI14 " + (f"{dv['rsi_now']}" if dv["rsi_now"] is not None else "-") + "): " + (
            " / ".join(f"{d['type']}{tags(d)} {et(d['t1'])} {d['p1']:,}(RSI {d['rsi1']}) → {et(d['t2'])} {d['p2']:,}(RSI {d['rsi2']})"
                       for d in dv["items"]) or "없음"))
    L.append("- 트랩(최근 4H 3개): " + (" / ".join(f"{x['type']} {x['level']:,}({x['name']}, {et(x['t'])} 봉, 꼬리 {x['wick_atr']}×ATR)"
                                           for x in st["traps"]) or "없음"))

    def ob(x):
        p = x["pts"]
        return (f"{x['price']:,} {x['grade']}{x['score']}" + (f"·{x['note']}" if x["note"] else "")
                + f"[반응{p['반응']}·크기{p['크기']}·두께{p['두께']}·TF{p['TF']}·거래량{p['거래량']}·소진{p['소진']}]")
    L.append("- 장애물 점수 위: " + (" / ".join(ob(x) for x in st["obstacles_above"]) or "없음"))
    L.append("- 장애물 점수 아래: " + (" / ".join(ob(x) for x in st["obstacles_below"]) or "없음"))
    tr = st.get("triangle")
    if tr:
        L.append(f"- 삼각수렴 후보(4H): 입구 {tr['entrance']:,}({tr['entrance_atr']}×ATR) · 거래량 {'감소' if tr['vol_down'] else '감소 아님'}(후반/전반 {tr['vol_ratio']})"
                 f" · 위 트리거 4H 종가 > {tr['trigger_up']:,} → 목표 {tr['target_up']:,} / 아래 트리거 < {tr['trigger_dn']:,} → 목표 {tr['target_dn']:,}"
                 + (f" · 꼭짓점 {et(tr['apex_t'])}" if tr.get("apex_t") else ""))
    else:
        L.append("- 삼각수렴 후보(4H): 없음")
    fb = st.get("fib")
    if fb:
        lv = " / ".join(f"{x['ratio']} {x['price']:,}({(x['price'] - price) / atr4:+.1f}×ATR)"
                        + (f"·레벨 겹침 {','.join(f'{c:,}' for c in x['confluence'])}" if x["confluence"] else "") for x in fb["levels"])
        L.append(f"- 피보 되돌림(20일 {fb['wave']} 파동 {fb['hi']:,}↔{fb['lo']:,}{'' if fb['confirmed'] else ' · 파동 미확정'}): {lv}")
    L.append(f"- (4H 거래량 중앙값 {st['vol_median_4h']:,} · 점수: 강≥8 중4~7 약≤3 · 자동값, 판단은 분석에서)")
    return L


# ---------------- 검증 Q·R ----------------

def verify_rows(rows, bars1h, atr_default):
    """rows: [{id, side(롱|숏), entry, sl, tp1, tp2, since(ts), entry_t(ts, 선택), atr(선택)}].

    since 이후 1H 봉에서 진입가 도달 시각을 찾고(entry_t가 있으면 그 시각부터), 이후
    Q = 유리 방향 최대 이동, R = 불리 방향 최대 이동(ATR 배수, 소수 1자리)과 SL·TP1·TP2 첫 도달 시각.
    같은 봉에 SL과 TP가 함께 닿으면 SL 우선.
    """
    out = []
    for r in rows:
        s = 1 if r["side"] == "롱" else -1
        atr = r.get("atr") or atr_default
        e = r["entry"]
        start = r.get("entry_t")
        bs = [b for b in bars1h if b["t"] + 3600 > (start or r.get("since", 0))]
        res = {"id": r.get("id"), "side": r["side"], "entry": e}
        if not start:
            hit = next((b for b in bs if (b["l"] <= e if s > 0 else b["h"] >= e)), None)
            if not hit:
                near = min((b["l"] for b in bs), default=None) if s > 0 else max((b["h"] for b in bs), default=None)
                res.update({"status": "진입가 미도달",
                            "closest": near, "closest_atr": None if near is None else round(abs(near - e) / atr, 1)})
                out.append(res)
                continue
            start = hit["t"]
        after = [b for b in bars1h if b["t"] >= start]
        res["entry_t"] = start
        if not after:                      # 진입 직후: 마감된 1H 봉이 아직 없음
            res.update({"Q": None, "R": None, "events": {}, "first": None,
                        "status": "진입 후 마감 봉 없음", "bars_after": 0})
            out.append(res)
            continue
        fav = max(((b["h"] - e) if s > 0 else (e - b["l"])) for b in after)
        adv = max(((e - b["l"]) if s > 0 else (b["h"] - e)) for b in after)
        res["Q"] = round(max(fav, 0) / atr, 1)
        res["R"] = round(max(adv, 0) / atr, 1)
        ev = {}
        for b in after:
            sl_hit = r.get("sl") is not None and (b["l"] <= r["sl"] if s > 0 else b["h"] >= r["sl"])
            for key in ("tp1", "tp2"):
                p = r.get(key)
                if p is not None and key not in ev and (b["h"] >= p if s > 0 else b["l"] <= p):
                    if not (sl_hit and "sl" not in ev):
                        ev[key] = b["t"]
            if sl_hit and "sl" not in ev:
                ev["sl"] = b["t"]
        res["events"] = {k: v for k, v in sorted(ev.items(), key=lambda kv: kv[1])}
        res["first"] = next(iter(res["events"]), None)
        res["status"] = "진입 후 진행 중" if not ev else "도달 이벤트 있음"
        res["bars_after"] = len(after)
        out.append(res)
    return out
