"""TradingView The Leap (CME 2026-11) 대회용 MBTZ 30분봉 계산값 수집.

실행: python -m monitor.contest
결과: output/contest.md (대회 예약 분석이 읽는 요약), output/contest.json
데이터: Yahoo Finance 공개 차트 API (CME 마이크로 비트코인 선물 근월물 MBT=F, 실패 시 BTC=F),
        Coinbase 현물 (베이시스 참고). 판단·매매안은 분석에서 하고 여기서는 계산만 한다.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from monitor import contest_shadow as shadow
from monitor import indicators as ind

UA = {"User-Agent": "Mozilla/5.0 (contest-monitor/1.0)"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
CB = "https://api.exchange.coinbase.com/products/BTC-USD/ticker"
ET = ZoneInfo("America/New_York")
OUT = Path(__file__).resolve().parent.parent / "output"
DATA = Path(__file__).resolve().parent.parent / "data"
SYMBOLS = ["MBT=F", "BTC=F"]   # 근월물 = 12월물(MBTZ2026, 12/24 만기)
POINT_VALUE = 0.10              # MBT 1계약: 가격 1포인트 = $0.10 (0.1 BTC)
SPAN = 1800


# ---------- 수집 ----------
def yahoo(sym, interval, rng, tries=3):
    for i in range(tries):
        try:
            r = requests.get(URL.format(sym=sym), params={"interval": interval, "range": rng,
                                                          "includePrePost": "true"},
                             headers=UA, timeout=20)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            bars = []
            for k, t in enumerate(res.get("timestamp") or []):
                o, h, l, c, v = (q[x][k] for x in ("open", "high", "low", "close", "volume"))
                if None in (o, h, l, c):
                    continue
                bars.append({"t": int(t), "o": o, "h": h, "l": l, "c": c, "v": v or 0})
            return bars, res.get("meta", {})
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (i + 1))
    return None, {}


def spot_price():
    try:
        r = requests.get(CB, headers=UA, timeout=15)
        r.raise_for_status()
        return float(r.json()["price"])
    except Exception:  # noqa: BLE001
        return None


# ---------- 계산 (외부 호출 없음) ----------
def ema(vals, n):
    if len(vals) < n:
        return None
    k = 2 / (n + 1)
    e = sum(vals[:n]) / n
    for v in vals[n:]:
        e = v * k + e * (1 - k)
    return e


def session_start(now_s):
    """CME 세션 시작 = 직전 18:00 ET (매일 17:00~18:00 휴장)."""
    now = datetime.fromtimestamp(now_s, timezone.utc).astimezone(ET)
    s = now.replace(hour=18, minute=0, second=0, microsecond=0)
    if now < s:
        s -= timedelta(days=1)
    return int(s.timestamp())


def vwap(bars, start):
    pv = vol = 0.0
    for b in bars:
        if b["t"] >= start and b["v"]:
            pv += (b["h"] + b["l"] + b["c"]) / 3 * b["v"]
            vol += b["v"]
    return pv / vol if vol else None


def fractals(bars, k=2):
    hi, lo = [], []
    for i in range(k, len(bars) - k):
        w = bars[i - k:i + k + 1]
        if bars[i]["h"] == max(x["h"] for x in w):
            hi.append(bars[i]["h"])
        if bars[i]["l"] == min(x["l"] for x in w):
            lo.append(bars[i]["l"])
    return hi, lo


def opening_range(bars, now_s):
    """오늘(ET) 09:30 시작 30분봉. 완성된 경우만."""
    d = datetime.fromtimestamp(now_s, timezone.utc).astimezone(ET)
    t = int(d.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    for b in bars:
        if b["t"] == t and b["done"]:
            return {"h": b["h"], "l": b["l"], "mid": (b["h"] + b["l"]) / 2}
    return None


def plan(side, entry, sl):
    r = abs(entry - sl)
    if r <= 0:
        return None
    sgn = 1 if side == "롱" else -1
    return {"side": side, "entry": entry, "sl": sl, "r": r,
            "tp1": entry + sgn * r, "tp2": entry + sgn * 2 * r,
            "risk_per_contract": r * POINT_VALUE}


def build(b30, b60, now_s, spot=None, symbol="MBT=F"):
    for b in b30:
        b["done"] = now_s >= b["t"] + SPAN
    done = [b for b in b30 if b["done"]]
    if len(done) < 60:
        raise ValueError("30분봉 부족")
    cl = [b["c"] for b in done]
    last = done[-1]
    price = b30[-1]["c"]
    a = ind.atr(done, 14)
    e20, e50 = ema(cl, 20), ema(cl, 50)
    r14 = ind.rsi(cl, 14)
    ss = session_start(now_s)
    vw = vwap(b30, ss)
    prev = [b for b in done if ss - 86400 <= b["t"] < ss - 3600]
    cur = [b for b in b30 if b["t"] >= ss]
    b4 = [x for x in ind.resample(b60 or [], 4, now_s) if x["done"]]
    c4 = [x["c"] for x in b4]
    e4 = ema(c4, 50)
    e4_prev = ema(c4[:-3], 50) if len(c4) > 53 else None
    orr = opening_range(b30, now_s)

    if e20 and e50 and vw:
        if abs(e20 - e50) < 0.3 * a:
            trend = "엉킴"
        elif e20 > e50 and last["c"] > vw:
            trend = "상승"
        elif e20 < e50 and last["c"] < vw:
            trend = "하락"
        else:
            trend = "혼조"
    else:
        trend = "계산 불가"
    htf = None
    if e4:
        slope = "↑" if e4_prev and e4 > e4_prev else ("↓" if e4_prev and e4 < e4_prev else "→")
        htf = {"ema50": e4, "slope": slope, "side": "위" if price > e4 else "아래"}

    # 셋업 후보 (마지막 완성봉 기준, 참고값)
    setups = []
    rng = last["h"] - last["l"] or 1e-9
    lows3 = min(b["l"] for b in done[-3:])
    highs3 = max(b["h"] for b in done[-3:])
    if trend == "상승":
        touch = last["l"] <= max(e20, vw) + 0.1 * a
        wick = (min(last["o"], last["c"]) - last["l"]) / rng
        if touch and last["c"] > e20 and last["c"] > last["o"] and wick >= 0.4:
            p = plan("롱", last["c"], lows3 - 0.2 * a)
            if p:
                setups.append({"id": "A", "name": "추세 눌림", **p})
    if trend == "하락":
        touch = last["h"] >= min(e20, vw) - 0.1 * a
        wick = (last["h"] - max(last["o"], last["c"])) / rng
        if touch and last["c"] < e20 and last["c"] < last["o"] and wick >= 0.4:
            p = plan("숏", last["c"], highs3 + 0.2 * a)
            if p:
                setups.append({"id": "A", "name": "추세 눌림", **p})
    if orr and vw and last["t"] > int(datetime.fromtimestamp(now_s, timezone.utc).astimezone(ET)
                                       .replace(hour=9, minute=30, second=0, microsecond=0).timestamp()):
        if last["c"] > orr["h"] and last["c"] > vw:
            p = plan("롱", last["c"], orr["mid"])
            if p:
                setups.append({"id": "B", "name": "오프닝 돌파", **p})
        elif last["c"] < orr["l"] and last["c"] < vw:
            p = plan("숏", last["c"], orr["mid"])
            if p:
                setups.append({"id": "B", "name": "오프닝 돌파", **p})

    hi, lo = fractals(done[-96:])
    above = sorted({round(x) for x in hi if x > price})[:3]
    below = sorted({round(x) for x in lo if x < price}, reverse=True)[:3]
    return {
        "generated_et": datetime.fromtimestamp(now_s, timezone.utc).astimezone(ET).strftime("%m/%d %H:%M"),
        "symbol": symbol, "price": price, "spot": spot,
        "basis": (price - spot) if spot else None,
        "last_bar_et": datetime.fromtimestamp(last["t"], timezone.utc).astimezone(ET).strftime("%m/%d %H:%M"),
        "atr30": a, "ema20": e20, "ema50": e50, "rsi14": r14, "vwap": vw, "trend": trend, "htf": htf,
        "session_hl": (max(b["h"] for b in cur), min(b["l"] for b in cur)) if cur else None,
        "prev_hl": (max(b["h"] for b in prev), min(b["l"] for b in prev)) if prev else None,
        "opening_range": orr, "swing_above": above, "swing_below": below, "setups": setups,
        "recent": [{"et": datetime.fromtimestamp(b["t"], timezone.utc).astimezone(ET).strftime("%H:%M"),
                    "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]} for b in done[-8:]],
    }


def n0(v):
    return "-" if v is None else f"{v:,.0f}"


def render(d):
    L = [f"# 대회 요약 MBTZ 30분봉 ({d['generated_et']} ET)", ""]
    L.append(f"- 종목 {d['symbol']} 현재가 {n0(d['price'])} · 마지막 완성봉 {d['last_bar_et']} ET"
             f" · 현물(Coinbase) {n0(d['spot'])} · 베이시스 {n0(d['basis'])}")
    L.append(f"- 30분 ATR14 {n0(d['atr30'])} · EMA20 {n0(d['ema20'])} · EMA50 {n0(d['ema50'])}"
             f" · VWAP(18:00 ET 세션) {n0(d['vwap'])} · RSI14 {n0(d['rsi14'])}")
    h = d["htf"]
    L.append(f"- 추세(30분) {d['trend']} · 4H EMA50 {n0(h['ema50'])} {h['slope']} (가격 {h['side']})"
             if h else f"- 추세(30분) {d['trend']} · 4H EMA50 계산 불가")
    if d["session_hl"]:
        L.append(f"- 이번 세션 고/저 {n0(d['session_hl'][0])} / {n0(d['session_hl'][1])}")
    if d["prev_hl"]:
        L.append(f"- 직전 세션 고/저 {n0(d['prev_hl'][0])} / {n0(d['prev_hl'][1])}")
    o = d["opening_range"]
    L.append(f"- 오프닝 레인지(09:30 봉) {n0(o['h'])} / {n0(o['l'])} · 중간 {n0(o['mid'])}" if o
             else "- 오프닝 레인지: 아직 없음(오늘 09:30 봉 미완성 또는 휴장)")
    L.append(f"- 30분 스윙 위: {' / '.join(map(n0, d['swing_above'])) or '없음'}"
             f" · 아래: {' / '.join(map(n0, d['swing_below'])) or '없음'}")
    L += ["", "## 셋업 후보 (자동 · 마지막 완성봉 기준, 판단은 분석에서)"]
    if d["setups"]:
        for s in d["setups"]:
            L.append(f"- {s['id']} {s['name']} {s['side']}: 진입 {n0(s['entry'])} · SL {n0(s['sl'])}"
                     f" ({n0(s['r'])}pt, 계약당 ${s['risk_per_contract']:,.0f}) · TP1 {n0(s['tp1'])}"
                     f" · TP2 {n0(s['tp2'])}")
    else:
        L.append("- 없음")
    L += ["", "## 최근 완성 30분봉 (ET)", "| 시각 | 시 | 고 | 저 | 종 | 거래량 |", "|---|---|---|---|---|---|"]
    for b in d["recent"]:
        L.append(f"| {b['et']} | {n0(b['o'])} | {n0(b['h'])} | {n0(b['l'])} | {n0(b['c'])} | {b['v']:,.0f} |")
    L.append("")
    L.append(f"(MBT 1계약 = 0.1 BTC · 1pt = ${POINT_VALUE:.2f} · 데이터 Yahoo {d['symbol']}, 지연 가능)")
    return "\n".join(L) + "\n"


def main():
    now_s = int(time.time())
    for sym in SYMBOLS:
        b30, _ = yahoo(sym, "30m", "10d")
        if b30 and len(b30) >= 80:
            break
    else:
        (OUT / "contest.md").write_text(
            f"# 대회 요약 ({datetime.now(ET):%m/%d %H:%M} ET)\n\n- ⚠ 선물 데이터 조회 실패(Yahoo)\n", encoding="utf-8")
        raise SystemExit(1)
    b60, _ = yahoo(sym, "60m", "60d")
    d = build(b30, b60 or [], now_s, spot_price(), sym)
    rows = shadow.update(DATA / "contest_shadow.csv", [b for b in b30 if b["done"]], now_s)
    OUT.mkdir(exist_ok=True)
    md = render(d) + "\n" + "\n".join(shadow.summary(rows)) + "\n"
    (OUT / "contest.md").write_text(md, encoding="utf-8")
    (OUT / "contest.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
