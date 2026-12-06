"""H4 출구 섀도 계산 (일요일 리뷰용): 같은 진입·같은 초기 SL로 출구 방식별 R 비교.

E0 = 현행: TP1 30% → SL 진입가 ±1%(이익 쪽) + 4H 스윙 트레일링, TP2 70%
E2 = TP1 30% → SL 이동 없이 4H 스윙 트레일링만, TP2 70%
E3 = TP 없이 진입 후 최고(숏: 최저) 4H 종가 ∓ 3×ATR 트레일링
E4 = MJ 방식(섀도 후보): 1.5R에서 50% → SL을 4H 스윙 트레일링으로, TP2에서 40%, 10% 러너는 4H 스윙 트레일링
공통: 1H 봉으로 체결 판정(같은 봉에 SL·TP 동시면 SL 우선), 4H 마감마다 트레일링 갱신(불리한 쪽 이동 금지),
      최대 14일 후 종가 청산, 데이터 끝까지 열려 있으면 '진행 중'(마지막 종가 평가).
비용: 왕복 수수료 0.02%(전체 수량) + SL·트레일링 청산분 슬리피지 0.1%(저유동성 0.2%는 slip_pct로).
4H 스윙 트레일링 = 확정된 직전 4H 스윙 저점(숏: 고점) ∓ 0.5×ATR.
"""
from .calc import atr_series

H = 3600


def _swings_known(bars4, k=2):
    """[(확정 시각, 'H'|'L', 가격)] — 스윙 i는 봉 i+k가 마감된 뒤에 알 수 있다."""
    out = []
    for i in range(k, len(bars4) - k):
        win = bars4[i - k:i + k + 1]
        known = bars4[i + k]["t"] + 4 * H
        if bars4[i]["h"] >= max(b["h"] for b in win):
            out.append((known, "H", bars4[i]["h"]))
        if bars4[i]["l"] <= min(b["l"] for b in win):
            out.append((known, "L", bars4[i]["l"]))
    return out


def simulate(row, bars1h, bars4h, method, fee_pct=0.02, slip_pct=0.1, max_days=14):
    s = 1 if row["side"] == "롱" else -1
    e, sl0 = row["entry"], row["sl"]
    risk = abs(e - sl0)
    t0 = row["entry_t"]
    end_t = t0 + max_days * 86400
    atrs = atr_series(bars4h)
    closes4 = [(b["t"] + 4 * H, b["c"], a) for b, a in zip(bars4h, atrs)]  # (마감 시각, 종가, ATR)
    sw = _swings_known(bars4h)
    tp1, tp2 = row.get("tp1"), row.get("tp2")
    if method in ("E0", "E2"):
        legs = [[0.3, tp1], [0.7, tp2]]
    elif method == "E4":
        legs = [[0.5, e + s * 1.5 * risk], [0.4, tp2], [0.1, None]]
    else:
        legs = [[1.0, None]]
    legs = [lg for lg in legs if lg[0] > 0]
    sl = sl0
    trail_on = method == "E3"
    first_done = False
    ext_close = None
    realized, remain, exits = 0.0, 1.0, []
    bars = [b for b in bars1h if b["t"] >= t0 and b["t"] < end_t]
    ci = 0
    for b in bars:
        # 이 1H 봉 시작 전에 마감된 4H 봉으로 트레일링 갱신
        while ci < len(closes4) and closes4[ci][0] <= b["t"]:
            ct, cc, ca = closes4[ci]
            ci += 1
            if ct <= t0 or not ca:
                continue
            if method == "E3":
                ext_close = cc if ext_close is None else (max(ext_close, cc) if s > 0 else min(ext_close, cc))
                cand = ext_close - s * 3 * ca
                sl = max(sl, cand) if s > 0 else min(sl, cand)
            elif trail_on:
                kind = "L" if s > 0 else "H"
                prev = [p for (kt, kd, p) in sw if kd == kind and kt <= ct]
                if prev:
                    cand = prev[-1] - s * 0.5 * ca
                    sl = max(sl, cand) if s > 0 else min(sl, cand)
        sl_hit = (b["l"] <= sl) if s > 0 else (b["h"] >= sl)
        if sl_hit:
            realized += remain * ((sl - e) * s / risk - slip_pct / 100 * e / risk)
            exits.append(("SL" if sl == sl0 else "트레일링", b["t"], remain))
            remain = 0
            break
        for lg in legs:
            frac, tgt = lg
            if frac <= 0 or tgt is None:
                continue
            if (b["h"] >= tgt) if s > 0 else (b["l"] <= tgt):
                realized += frac * (tgt - e) * s / risk
                remain -= frac
                exits.append((f"TP {tgt:,.0f}", b["t"], frac))
                lg[0] = 0
                if not first_done:
                    first_done = True
                    trail_on = True
                    if method == "E0":
                        be = e * (1 + s * 0.01)
                        sl = max(sl, be) if s > 0 else min(sl, be)
        if remain <= 1e-9:
            break
    status = "종결"
    if remain > 1e-9:
        last = bars[-1] if bars else None
        if last is None:
            return {"method": method, "status": "데이터 없음"}
        realized += remain * (last["c"] - e) * s / risk
        if last["t"] + H >= end_t:
            exits.append(("시간 청산", last["t"], remain))
        else:
            status = "진행 중"
    R = realized - fee_pct / 100 * e / risk
    return {"method": method, "R": round(R, 2), "status": status,
            "exits": [{"why": w, "t": t, "frac": round(f, 2)} for w, t, f in exits]}


def compare(rows, bars1h, bars4h, methods=("E0", "E2", "E3", "E4")):
    out = []
    for r in rows:
        res = {"id": r.get("id"), "side": r["side"], "entry": r["entry"]}
        for m in methods:
            res[m] = simulate(r, bars1h, bars4h, m, slip_pct=r.get("slip_pct", 0.1))
        out.append(res)
    return out
