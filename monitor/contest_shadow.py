"""대회 진입안 섀도 추적 (외부 호출 없음).

data/contest_shadow.csv 의 진입안을 30분봉으로 따라가며 체결·만료·TP·SL 결과를 채운다.
규칙(2026-12-09 사용자 지시): 지정가·역지정가가 제시 후 8시간 안에 닿지 않으면 '만료'(폐기).
- 체결은 제시 시각 다음 30분봉부터 확인(같은 봉 안의 과거 가격으로 체결되는 착시 방지)
- 체결 봉에서는 SL만 확인, 같은 봉에 TP와 SL이 같이 닿으면 SL 우선(보수적)
- TP1 도달 시 절반 익절 + SL 본전 이동, 나머지는 TP2 또는 본전
- flat_by_et가 있으면 그 시각 직전 봉 종가로 남은 수량 청산
"""
import csv
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SPAN = 1800
EXPIRE_H = 8
POINT_VALUE = 0.10
FIELDS = ["id", "created_et", "source", "setup", "side", "order", "entry", "sl", "tp1", "tp2", "qty",
          "expire_et", "flat_by_et", "status", "fill_et", "exit_et", "exit_price", "r", "pnl_usd", "note"]
OPEN = ("대기", "보유", "보유(TP1)")


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp()) if s else None


def et(t):
    return datetime.fromtimestamp(t, ET).strftime("%Y-%m-%d %H:%M")


def _filled(row, b):
    e, side, order = float(row["entry"]), row["side"], row["order"]
    if side == "롱":
        return b["l"] <= e if order == "지정가" else b["h"] >= e
    return b["h"] >= e if order == "지정가" else b["l"] <= e


def evaluate(row, bars, now_s):
    """row(dict, 문자열 값)를 bars(완성 30분봉, 오래된 순)로 갱신해 돌려준다."""
    if row["status"] not in OPEN:
        return row
    r = dict(row)
    created = ts(r["created_et"])
    expire = ts(r["expire_et"]) if r.get("expire_et") else created + EXPIRE_H * 3600
    r["expire_et"] = et(expire)
    flat = ts(r.get("flat_by_et") or "")
    long_ = r["side"] == "롱"
    entry, sl = float(r["entry"]), float(r["sl"])
    tp1 = float(r["tp1"]) if r.get("tp1") else None
    tp2 = float(r["tp2"])
    risk = abs(entry - sl)
    qty = float(r.get("qty") or 1)
    start = created - created % SPAN + SPAN
    fill_t = ts(r["fill_et"]) if r.get("fill_et") else None
    half_done = r["status"] == "보유(TP1)"
    realized = 0.5 if half_done else 0.0     # TP1 절반 = +0.5R

    def hit_sl(b, stop):
        return b["l"] <= stop if long_ else b["h"] >= stop

    def hit_tp(b, p):
        return b["h"] >= p if long_ else b["l"] <= p

    def close(t, price, status, rr):
        r.update(status=status, exit_et=et(t), exit_price=f"{price:.0f}", r=f"{rr:.2f}",
                 pnl_usd=f"{rr * risk * POINT_VALUE * qty:.0f}")
        return r

    for b in bars:
        if b["t"] < start:
            continue
        if fill_t is None:
            if b["t"] >= expire:
                r["status"] = "만료"
                r["note"] = (r.get("note") or "") + " 8시간 내 미도달"
                return r
            if flat and b["t"] + SPAN > flat:
                r["status"] = "만료"
                r["note"] = (r.get("note") or "") + " 청산 시각 전 미체결"
                return r
            if _filled(r, b):
                fill_t = b["t"]
                r["status"], r["fill_et"] = "보유", et(b["t"])
                if hit_sl(b, sl):
                    return close(b["t"], sl, "손절", -1.0)
            continue
        if b["t"] <= fill_t:
            continue
        if flat and b["t"] + SPAN > flat:
            last = [x for x in bars if x["t"] + SPAN <= flat]
            px = last[-1]["c"] if last else b["o"]
            move = (px - entry) / risk * (1 if long_ else -1)
            rest = 0.5 if half_done else 1.0
            return close(b["t"], px, "청산(시각)", realized + rest * move)
        stop = entry if half_done else sl
        if hit_sl(b, stop):
            return close(b["t"], stop, "본전(TP1 후)" if half_done else "손절",
                         realized if half_done else -1.0)
        if tp1 and not half_done and hit_tp(b, tp1):
            half_done, realized = True, 0.5 * abs(tp1 - entry) / risk
            r["status"] = "보유(TP1)"
        if hit_tp(b, tp2):
            rest = 0.5 if half_done else 1.0
            return close(b["t"], tp2, "익절(TP2)", realized + rest * abs(tp2 - entry) / risk)
    if fill_t is None and now_s >= expire:
        r["status"] = "만료"
        r["note"] = (r.get("note") or "") + " 8시간 내 미도달"
    return r


def update(path, bars, now_s):
    p = Path(path)
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = [evaluate(r, bars, now_s) for r in rows]
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in out:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    return out


def summary(rows):
    done = [r for r in rows if r["status"] not in OPEN and r["status"] != "만료" and r.get("r")]
    rs = [float(r["r"]) for r in done]
    lines = ["## 섀도 진입안 추적 (8시간 미도달 = 만료)"]
    if not rows:
        return lines + ["- 기록 없음"]
    wins = sum(1 for x in rs if x > 0)
    lines.append(f"- 종결 {len(done)}건 · 승 {wins} · 합계 {sum(rs):+.2f}R · 만료 "
                 f"{sum(1 for r in rows if r['status'] == '만료')}건 · 진행 "
                 f"{sum(1 for r in rows if r['status'] in OPEN)}건")
    lines += ["| id | 제시 | 셋업 | 방향 | 진입 | SL | TP2 | 상태 | R |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows[-8:]:
        lines.append(f"| {r['id']} | {r['created_et'][5:]} | {r['setup']} | {r['side']} | {r['entry']} | "
                     f"{r['sl']} | {r['tp2']} | {r['status']} | {r.get('r') or '-'} |")
    return lines
