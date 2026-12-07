"""매매안 계산 (외부 호출 없음, 테스트 가능).

Claude 분석이 매 실행 새로 짜던 계산을 고정한 모듈입니다.
규칙 원문은 예약 작업 프롬프트(v12.3.x)의 B·C 섹션이며, 값은 아래 상수로 모았습니다.
"""
import math

LEVERAGE = 5
FEE_PCT = 0.02            # 왕복 수수료 가정(%), 2027-01-01 이후 새 수수료 확인 전 0.10(=0.05%/회×2)
SLIP_PCT = 0.1            # SL 슬리피지(%), 저유동성·돌파 추격 0.2
LIQ_PCT = 15.0            # 예상 청산가 거리(%) ≈ 진입 × 0.85 / 1.15
LIQ_PCT_BY_LEV = {5: 15.0, 3: 28.3}  # H3 SL 7.5~12%는 3배 격리(롱 ×0.717·숏 ×1.283)
H3_SL_3X_PCT, H3_SL_MAX_PCT = 7.5, 12.0
H3_MAX_SL_5X, H3_MAX_SL_3X = H3_SL_3X_PCT, H3_SL_MAX_PCT   # 별칭(v13.5 PR #4)
BE_OFFSET_PCT = 1.0       # TP1 익절 후 SL을 진입가 ±1%로 이동(유리한 쪽으로 가정)
MARGIN_CAP = {"높음": 30, "보통": 45, "낮음": 60, "A급": 70}
RR_MIN = {"정규": 2.5, "탐색": 2.0, "단기": 1.5, "S3": 1.8}  # S3 TP = 2R(수수료·슬리피지 차감 후 약 1.9)
RISK_BY_GRADE = {"H3": 0.5, "탐색": 1.0, "규칙 외": 1.0, "재량": 1.0, "규칙 외 역추세": 0.5, "재량 역추세": 0.5,
                 "정규": 2.0, "단기": 0.5, "S3": 0.5}  # 재량 = 규칙 외(v13.8.1 용어), 역추세 0.5%(v13.5), 탐색 = 섀도 기록용
HOLD_DAYS = {"H3": 7, "단기": 1.5, "S3": 2, "default": 3}   # 펀딩 비용 추정용 평균 보유일
SHORT_SL_MIN_PCT, SHORT_SL_MAX_PCT = 1.0, 2.5   # 단기(S1) SL 거리 범위(%): 로빈후드 TP·SL 최소 1% 제약, 1H ATR 기준은 분석이 판단
S3_SL_MIN_PCT, S3_SL_MAX_PCT = 2.0, 6.0   # S3 SL = max(2%, 4H ATR), 6% 초과면 건너뜀(short.md)


def side_sign(side):
    s = str(side).strip().lower()
    if s in ("롱", "long", "buy", "l"):
        return 1
    if s in ("숏", "short", "sell", "s"):
        return -1
    raise ValueError(f"side를 알 수 없음: {side}")


def pct_dist(a, b):
    return abs(a - b) / a * 100


# ---------------- 1회 위험 ----------------

def tier_risk_pct(peak_capital):
    """최고 자본(B16) 기준 구간 %."""
    for lim, r in ((5000, 5.0), (10000, 4.0), (20000, 3.0), (40000, 2.5)):
        if peak_capital < lim:
            return r
    return 2.0


def applied_risk_pct(grade, capital, peak_capital, confirmed_group=False,
                     cooldown=False, h3_pct=None):
    """등급별 적용 1회 위험 %와 상태.

    - 서킷 브레이커: 최고 자본 대비 −10% 이하 절반, −20% 이하 신규 중지
    - 한도 위반 쿨다운: 절반 (서킷 브레이커와 겹쳐도 한 번만 절반)
    - 우위 확인 그룹의 정규 = 최고 자본 구간 %
    """
    dd = (capital / peak_capital - 1) * 100 if peak_capital else 0.0
    if grade == "정규" and confirmed_group:
        base = tier_risk_pct(peak_capital)
    elif grade == "H3" and h3_pct:
        base = h3_pct
    else:
        base = RISK_BY_GRADE[grade]
    base = min(base, tier_risk_pct(peak_capital))
    notes = []
    if dd <= -20:
        return 0.0, dd, ["서킷 브레이커 −20%: 신규 진입 중지"]
    half = False
    if dd <= -10:
        half = True
        notes.append("서킷 브레이커 −10%: 절반")
    if cooldown:
        half = True
        notes.append("한도 위반 쿨다운: 절반")
    return (base / 2 if half else base), dd, notes


# ---------------- 규모 ----------------

def size(capital, risk_pct, entry, sl, margin_cap_pct, slip_pct=SLIP_PCT, fee_pct=FEE_PCT, leverage=LEVERAGE):
    sl_pct = pct_dist(entry, sl)
    eff = sl_pct + fee_pct + slip_pct
    notional = capital * risk_pct / 100 / (eff / 100)
    margin = notional / leverage
    cap = capital * margin_cap_pct / 100
    capped = margin > cap
    if capped:
        margin, notional = cap, cap * leverage
    qty = math.floor(notional / entry * 1e4) / 1e4
    notional = qty * entry
    loss = notional * eff / 100
    return {
        "sl_pct": sl_pct, "eff_pct": eff, "notional": notional, "margin": notional / leverage,
        "margin_pct": notional / leverage / capital * 100, "leverage": leverage, "qty": qty, "loss": loss,
        "risk_pct_actual": loss / capital * 100, "capped": capped,
    }


def liq_pct(leverage=LEVERAGE):
    return LIQ_PCT_BY_LEV.get(leverage, 100 / leverage - 5.0)


def liq_price(entry, side, leverage=LEVERAGE):
    d = liq_pct(leverage)
    return entry * (1 - d / 100) if side_sign(side) > 0 else entry * (1 + d / 100)


def h3_leverage(sl_pct):
    """H3 SL 거리 → 쓸 레버리지(5 또는 3), 12% 초과면 None(건너뜀)."""
    if sl_pct <= H3_MAX_SL_5X:
        return LEVERAGE
    if sl_pct <= H3_MAX_SL_3X:
        return 3
    return None


# ---------------- 손익비·기준 EV ----------------

def p2_of(tp2_over_sl):
    if tp2_over_sl <= 5:
        return 0.45
    if tp2_over_sl <= 8:
        return 0.38
    return 0.20


def expected_funding_pct(side, funding_8h_pct, q=None, hold_days=3):
    """보유 기간 예상 펀딩 '비용'(%, 명목 대비). 받는 쪽이면 0으로 둔다(보수적).

    현재 펀딩은 극단값이 오래가지 않으므로 p5~p95로 자른 뒤 중앙값(p50)과 반반 섞는다.
    Deribit 펀딩을 대용으로 쓰며 로빈후드 실제 펀딩과 다를 수 있다.
    """
    if funding_8h_pct is None:
        return 0.0
    p50, lo, hi = 0.002, -0.0023, 0.0268
    if q:
        p50, lo, hi = q.get("p50", p50), q.get("p5", lo), q.get("p95", hi)
    f = 0.5 * min(max(funding_8h_pct, lo), hi) + 0.5 * p50
    cost = side_sign(side) * f * hold_days * 3
    return max(cost, 0.0)


def evaluate(side, entry, sl, tp1=None, tp2=None, slip_pct=SLIP_PCT, fee_pct=FEE_PCT,
             funding_8h_pct=None, funding_q=None, hold_days=3):
    """가중 손익비, p1·p2, 기준 EV(R), 펀딩 비용 반영 EV."""
    s = side_sign(side)
    sl_pct = pct_dist(entry, sl)
    eff = sl_pct + fee_pct + slip_pct
    out = {"sl_pct": sl_pct}
    if (sl - entry) * s >= 0:
        raise ValueError("SL이 진입가의 잘못된 쪽에 있음")
    fund = expected_funding_pct(side, funding_8h_pct, funding_q, hold_days)
    out["funding_cost_pct"] = fund
    out["funding_cost_R"] = fund / sl_pct
    if not tp1:
        return out  # H3: TP 없음
    t1 = (tp1 - entry) * s / entry * 100
    t2 = (tp2 - entry) * s / entry * 100 if tp2 else t1
    if t1 <= 0 or t2 < t1:
        raise ValueError("TP 순서·방향 오류")
    rr = 0.3 * (t1 - fee_pct) / eff + 0.7 * (t2 - fee_pct) / eff
    p1 = sl_pct / (sl_pct + t1)
    p2 = p2_of(t2 / sl_pct)
    r1, r2 = (t1 - fee_pct) / sl_pct, (t2 - fee_pct) / sl_pct
    r_be = (BE_OFFSET_PCT - fee_pct) / sl_pct
    r_loss = eff / sl_pct
    ev = p1 * (0.3 * r1 + 0.7 * (p2 * r2 + (1 - p2) * r_be)) - (1 - p1) * r_loss
    out.update({"tp1_pct": t1, "tp2_pct": t2, "rr": rr, "p1": p1, "p2": p2,
                "ev_R": ev, "ev_net_R": ev - out["funding_cost_R"]})
    return out


def evaluate_single(side, entry, sl, tp, slip_pct=SLIP_PCT, fee_pct=FEE_PCT,
                    funding_8h_pct=None, funding_q=None, hold_days=1.5):
    """단기(S1): TP 1개(전량)·SL. 손익비 = 순수익%÷실효 위험%, p = SL÷(SL+TP), EV(R)."""
    s = side_sign(side)
    sl_pct = pct_dist(entry, sl)
    if (sl - entry) * s >= 0:
        raise ValueError("SL이 진입가의 잘못된 쪽에 있음")
    t = (tp - entry) * s / entry * 100
    if t <= 0:
        raise ValueError("TP 방향 오류")
    eff = sl_pct + fee_pct + slip_pct
    fund = expected_funding_pct(side, funding_8h_pct, funding_q, hold_days)
    p = sl_pct / (sl_pct + t)
    r_win, r_loss = (t - fee_pct) / sl_pct, eff / sl_pct
    ev = p * r_win - (1 - p) * r_loss
    return {"sl_pct": sl_pct, "tp1_pct": t, "tp2_pct": t, "rr": (t - fee_pct) / eff, "p1": p, "p2": None,
            "ev_R": ev, "funding_cost_pct": fund, "funding_cost_R": fund / sl_pct,
            "ev_net_R": ev - fund / sl_pct, "cost_R": (fee_pct + slip_pct) / sl_pct}


def group_ev(n, mean_R, base_ev):
    """그룹 EV 추정 = (n × 실측 평균 R + 30 × 기준 EV) ÷ (n + 30)."""
    return (n * mean_R + 30 * base_ev) / (n + 30)


def win_rate_se(n, p=0.5):
    """승률 표준오차(%p). 우위 판정 참고용."""
    return math.sqrt(p * (1 - p) / n) * 100 if n else None


# ---------------- 필터 점검 ----------------

def checks(grade, side, entry, sl, tp1, atr, ev, sz):
    """규칙 위반 항목 목록(빈 목록이면 통과)."""
    bad = []
    lev = sz.get("leverage", LEVERAGE)
    if grade == "S3":
        if sz["sl_pct"] < S3_SL_MIN_PCT - 0.05:
            bad.append(f"S3 SL {sz['sl_pct']:.2f}% < {S3_SL_MIN_PCT}%")
        if sz["sl_pct"] > S3_SL_MAX_PCT + 1e-9:
            bad.append(f"S3 SL {sz['sl_pct']:.2f}% > {S3_SL_MAX_PCT}% → 건너뜀")
        if ev.get("rr") is not None and ev["rr"] < RR_MIN["S3"]:
            bad.append(f"S3 손익비 {ev['rr']:.2f} < {RR_MIN['S3']}")
        if liq_pct(lev) < 2 * sz["sl_pct"]:
            bad.append("청산가 거리 < SL 거리×2")
        return bad
    if grade == "단기":
        if sz["sl_pct"] < SHORT_SL_MIN_PCT - 1e-9:
            bad.append(f"단기 SL {sz['sl_pct']:.2f}% < {SHORT_SL_MIN_PCT}%")
        if sz["sl_pct"] > SHORT_SL_MAX_PCT + 1e-9:
            bad.append(f"단기 SL {sz['sl_pct']:.2f}% > {SHORT_SL_MAX_PCT}% → 건너뜀")
        if ev.get("rr") is not None and ev["rr"] < RR_MIN["단기"]:
            bad.append(f"단기 손익비 {ev['rr']:.2f} < {RR_MIN['단기']}")
        if liq_pct(lev) < 2 * sz["sl_pct"]:
            bad.append("청산가 거리 < SL 거리×2")
        return bad
    if grade == "H3":
        lev = sz.get("leverage", LEVERAGE)
        if sz["sl_pct"] > H3_SL_MAX_PCT + 1e-9:
            bad.append(f"H3 SL 거리 >{H3_SL_MAX_PCT:g}% → 건너뜀")
        elif sz["sl_pct"] > H3_SL_3X_PCT + 1e-9 and lev > 3:
            bad.append("H3 SL 7.5~12% → 레버리지 3배 필요(leverage 3)")
        elif liq_pct(lev) < 2 * sz["sl_pct"]:
            bad.append("청산가 거리 < SL 거리×2")
        return bad
    sl_d, need = abs(entry - sl), max(atr or 0, entry * 0.01)
    if sl_d < need - 1e-9:
        bad.append(f"SL 최소 거리 미달({sl_d:,.0f} < {need:,.0f})")
    if tp1:
        t1_d = abs(tp1 - entry)
        need1 = max(1.5 * (atr or 0), entry * 0.02)
        if t1_d < need1 - 1e-9:
            bad.append(f"TP1 거리 미달({t1_d:,.0f} < {need1:,.0f})")
        if t1_d > 3 * sl_d + 1e-9:
            bad.append("TP1이 SL 거리 3배 초과")
    if grade in RR_MIN and ev.get("rr") is not None and ev["rr"] < RR_MIN[grade]:
        bad.append(f"가중 손익비 {ev['rr']:.2f} < {RR_MIN[grade]}")
    if liq_pct(lev) < 2 * sz["sl_pct"]:
        bad.append("청산가 거리 < SL 거리×2")
    return bad


def app_price(price, offset_usd):
    """앱 입력가 = Coinbase 가격 + 베이시스 + B18 (10달러 반올림)."""
    return round((price + offset_usd) / 10) * 10


# ---------------- H3 추세 추종 ----------------

def atr_series(bars, period=14):
    """완성봉 각각의 Wilder ATR (앞쪽 period개는 None)."""
    out, a = [None] * len(bars), None
    for i in range(1, len(bars)):
        pc, b = bars[i - 1]["c"], bars[i]
        tr = max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc))
        if i <= period:
            a = tr if a is None else a + tr
            if i == period:
                a /= period
                out[i] = a
        else:
            a += (tr - a) / period
            out[i] = a
    return out


def h3_state(bars4, lookback=120, max_sl_pct=H3_MAX_SL_3X, period=14, ma200=None):
    """완성 4H 봉 목록 → 현재 20일 범위와 신호 목록.

    신호: 마감 종가 > 직전 lookback개 봉 최고가(롱) / < 최저가(숏).
    lev = 쓸 레버리지(SL ≤7.5% 5배, 7.5~12% 3배), skip = 12% 초과(건너뜀).
    ma200(일봉, 선택)을 주면 ma200_ok = 순방향(롱은 종가>MA200, 숏은 종가<MA200)만 실전(v13.5).
    """
    done = [b for b in bars4 if b.get("done", True)]
    atrs = atr_series(done, period)
    sig = []
    for i in range(lookback, len(done)):
        win = done[i - lookback:i]
        hi, lo = max(b["h"] for b in win), min(b["l"] for b in win)
        b, a = done[i], atrs[i]
        side = "롱" if b["c"] > hi else "숏" if b["c"] < lo else None
        if not side or not a:
            continue
        s = side_sign(side)
        sl = b["c"] - s * 2 * a
        sig.append({
            "t": b["t"], "side": side, "close": b["c"], "level": hi if s > 0 else lo, "atr": a,
            "sl": sl, "sl_pct": pct_dist(b["c"], sl), "skip": pct_dist(b["c"], sl) > max_sl_pct,
            "lev": None if pct_dist(b["c"], sl) > max_sl_pct else h3_leverage(pct_dist(b["c"], sl)),
            "ma200_ok": None if not ma200 else ((b["c"] > ma200) if s > 0 else (b["c"] < ma200)),
            "chase_limit": b["c"] + s * a, "valid_until": b["t"] + 4 * 3600 + 4 * 3600,
        })
    cur = None
    if len(done) >= lookback:
        win = done[-lookback:]
        cur = {"hi20": max(b["h"] for b in win), "lo20": min(b["l"] for b in win),
               "atr": atrs[-1], "last_t": done[-1]["t"], "bars": len(done)}
    return cur, sig


def h3_trail(bars4, entry_t, side, prev_sl=None, period=14, mult=3.0, max_days=14):
    """H3 보유 포지션의 트레일링 SL. 진입 후 마감된 4H 종가 최고(숏: 최저) ∓ 3×ATR, 불리한 쪽 이동 금지."""
    done = [b for b in bars4 if b.get("done", True)]
    atrs = atr_series(done, period)
    s = side_sign(side)
    after = [(b, a) for b, a in zip(done, atrs) if b["t"] >= entry_t and a]
    if not after:
        return {"sl": prev_sl, "note": "진입 후 마감된 4H 봉 없음"}
    ext = max(b["c"] for b, _ in after) if s > 0 else min(b["c"] for b, _ in after)
    a = after[-1][1]
    new = ext - s * mult * a
    if prev_sl is not None and (new - prev_sl) * s < 0:
        new = prev_sl
    expiry = entry_t + max_days * 86400
    return {"sl": new, "extreme_close": ext, "atr": a, "expiry_t": expiry,
            "moved": prev_sl is None or abs(new - prev_sl) > 1e-9}
