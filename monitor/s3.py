"""S3 실시간 모드(5일 돌파 리테스트 지정가)와 22시 취침 전 점검.

S3 규칙(2026-12-06 사전 등록 백테스트, backtest-data 브랜치 backtest/s1/s3_backtest.py):
- 1H 봉이 ET 08~22시에 마감될 때만 판단
- 방향: 일봉 MA50·MA200 둘 다 위 = 롱만 / 둘 다 아래 = 숏만
- 신호: 마감된 1H 종가가 직전 120개 1H 봉(5일) 최고가(롱)/최저가(숏) 돌파
- 주문: 돌파 레벨에 리테스트 지정가 + SL·TP 동시 설정
  SL 거리 = max(2%, 4H ATR) (6% 초과면 건너뜀), TP = 2R(전량)
- 유효: 12시간 또는 23시 중 빠른 시각. 체결 전에 TP 방향으로 TP 거리 절반 넘게 가면 취소
- 사이즈는 공개 저장소에 자본을 남기지 않도록 '자본의 x%' 증거금으로만 표시
"""
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def _n(x):
    return f"{x:,.0f}"


def _et(ts, fmt="%H:%M"):
    return datetime.fromtimestamp(ts, ET).strftime(fmt)


def margin_pct(risk_pct, sl_pct, cost_pct, lev=5):
    """1회 위험 risk_pct(자본 %)를 지키는 증거금(자본 %)."""
    return risk_pct / (sl_pct + cost_pct) * 100 / lev


def signal(c1h, now_s, atr4, ma50, ma200, sc):
    """방금 마감된 1H 봉의 S3 신호. 없으면 None."""
    done = [c for c in c1h if c["t"] + 3600 <= now_s]
    look = sc.get("lookback_bars", 120)
    if len(done) < look + 1 or not atr4 or not ma50 or not ma200:
        return None
    b = done[-1]
    h0, h1 = sc.get("hours_et", [8, 22])
    close_hour = datetime.fromtimestamp(b["t"] + 3600, ET).hour
    if not (h0 <= close_hour <= h1):
        return None
    c = b["c"]
    side = "롱" if c > ma50 and c > ma200 else "숏" if c < ma50 and c < ma200 else None
    if not side:
        return None
    win = done[-1 - look:-1]
    lv = max(x["h"] for x in win) if side == "롱" else min(x["l"] for x in win)
    if (side == "롱" and c <= lv) or (side == "숏" and c >= lv):
        return None
    s = 1 if side == "롱" else -1
    dist = max(lv * sc.get("sl_min_pct", 2.0) / 100, atr4)
    slp = dist / lv * 100
    if slp > sc.get("sl_max_pct", 6.0):
        return {"skip": f"SL {slp:.1f}% > {sc.get('sl_max_pct', 6.0)}%", "side": side, "bar_t": b["t"]}
    tp_r = sc.get("tp_r", 2.0)
    tp = lv + tp_r * dist * s
    return {"side": side, "close": c, "level": lv, "sl": lv - dist * s, "tp": tp, "sl_pct": slp,
            "half": lv + (tp - lv) * 0.5, "bar_t": b["t"],
            "margin_pct": margin_pct(sc.get("risk_pct", 0.5), slp, sc.get("cost_pct", 0.12))}


def signal_msg(sg, now_s, sc):
    side = sg["side"]
    word = ("최고가", "돌파") if side == "롱" else ("최저가", "이탈")
    exp = min(sg["bar_t"] + 3600 + sc.get("valid_hours", 12) * 3600, _today_at(now_s, 23))
    return "\n".join([
        f"🔵 S3 | 5일 {word[1]} 리테스트 {side}",
        f"상황: 1H 종가 {_n(sg['close'])}이 5일 {word[0]} {_n(sg['level'])} {word[1]} ({_et(sg['bar_t'] + 3600)} 마감)",
        f"할 일: {'Buy' if side == '롱' else 'Sell'} 지정가 {_n(sg['level'])} + SL·TP 동시 설정 · 보유 포지션·다른 대기 지정가가 있으면 걸지 않기",
        f"주문: 진입 {_n(sg['level'])} · SL {_n(sg['sl'])} ({sg['sl_pct']:.1f}%) · TP {_n(sg['tp'])}({sc.get('tp_r', 2.0):g}R, 전량)",
        f"사이즈: 증거금 = 자본의 {sg['margin_pct']:.1f}% / 5배 (1회 위험 {sc.get('risk_pct', 0.5):g}%)",
        f"유효: {_et(exp)} ET까지 · 체결 전 {_n(sg['half'])} {'위' if side == '롱' else '아래'}로 먼저 가면 취소",
    ]), exp


def _today_at(now_s, hour):
    d = datetime.fromtimestamp(now_s, ET)
    return int(d.replace(hour=hour, minute=0, second=0, microsecond=0).timestamp())


def run(c1h, now_s, atr4, daily, ctx, state, cfg, alerts_doc):
    """S3 신호·대기 지정가 추적. 반환: (메시지 목록, 요약용 dict)."""
    sc = cfg.get("s3") or {}
    st = state.setdefault("s3", {"pending": None, "log": []})
    msgs = []
    # 1) 대기 중 지정가: 도달 / 취소 / 만료
    p = st.get("pending")
    if p:
        long_ = p["side"] == "롱"
        hi, lo = ctx["high_since_last"], ctx["low_since_last"]
        touched = (lo <= p["level"]) if long_ else (hi >= p["level"])
        ran = (hi >= p["half"]) if long_ else (lo <= p["half"])
        if touched:
            msgs.append("\n".join([
                f"🔵 S3 | 지정가 {_n(p['level'])} 도달 ({p['side']})",
                "상황: 체결 가능성 높음",
                f"할 일: 앱에서 체결 확인 → SL {_n(p['sl'])} · TP {_n(p['tp'])}가 전체 수량에 걸려 있는지 확인",
            ]))
            st["log"].append({**p, "result": "도달", "t_end": now_s})
            st["pending"] = None
        elif ran:
            msgs.append("\n".join([
                f"🔵 S3 | 지정가 취소 ({p['side']} {_n(p['level'])})",
                f"상황: 체결 전 {_n(p['half'])} 넘어 TP 방향으로 먼저 이동",
                "할 일: 미체결 지정가 취소 · 추격 진입 금지",
            ]))
            st["log"].append({**p, "result": "취소(선행 이탈)", "t_end": now_s})
            st["pending"] = None
        elif now_s >= p["exp"]:
            st["log"].append({**p, "result": "만료", "t_end": now_s})
            st["pending"] = None
    # 2) 새 신호 (마감 봉마다 1회)
    done = [c for c in c1h if c["t"] + 3600 <= now_s]
    if sc.get("enabled") and done and st.get("last_bar") != done[-1]["t"]:
        st["last_bar"] = done[-1]["t"]
        sg = signal(c1h, now_s, atr4, daily.get("ma50"), daily.get("ma200"), sc)
        today = datetime.fromtimestamp(now_s, ET).date().isoformat()
        sent_today = [x for x in st["log"] if x.get("day") == today and x.get("sent")]
        if sg and not sg.get("skip") and not st.get("pending"):
            block = alerts_doc.get("s3_block")
            rec = {k: round(v, 1) if isinstance(v, float) else v for k, v in sg.items()}
            rec.update({"day": today, "t": now_s})
            if block:
                rec.update({"sent": False, "result": f"차단({block})"})
                st["log"].append(rec)
            elif len(sent_today) >= sc.get("max_per_day", 2):
                rec.update({"sent": False, "result": "하루 한도"})
                st["log"].append(rec)
            else:
                text, exp = signal_msg(sg, now_s, sc)
                rec.update({"sent": True, "exp": exp})
                st["pending"] = rec
                msgs.append(text)
    st["log"] = st["log"][-30:]
    return msgs, {"pending": st.get("pending"), "recent": st["log"][-8:]}


def bedtime(now_s, state, cfg, rules, alerts_doc, price):
    """ET 22시 첫 실행에 1회: 취침 전 점검."""
    hour = cfg.get("bedtime_hour_et", 22)
    d = datetime.fromtimestamp(now_s, ET)
    if d.hour != hour or state.get("bedtime_date") == d.date().isoformat():
        return None
    state["bedtime_date"] = d.date().isoformat()
    L = [f"🌙 취침 전 점검 ({hour}:00)", f"현재: {price:,.0f}"]
    p = (state.get("s3") or {}).get("pending")
    if p:
        L.append(f"- S3 미체결 지정가 {p['side']} {_n(p['level'])}: 23시 전 취소 (밤사이 미체결 주문 없음 규칙)")
    done = set(state.get("done", []))
    orders = [r for r in rules or [] if r.get("id") not in done and (r.get("plan") or {}).get("entry")
              and r.get("kind") in ("진입 검토", "단기")]
    for r in orders[:3]:
        pl = r["plan"]
        L.append(f"- 대기 주문안: {pl.get('scenario') or r['id']} {_n(pl['entry'])} → 밤사이 유지면 SL·TP 동시 설정 확인")
    if alerts_doc.get("bedtime_note"):
        L.append(f"- 분석 메모: {alerts_doc['bedtime_note']}")
    L.append("할 일: 보유 포지션 SL·TP가 전체 수량에 걸려 있는지 확인 · 재량 지정가는 23시 전 정리 · 일일 잠금(−2%·2연패)이면 내일까지 신규 없음")
    return "\n".join(L)
