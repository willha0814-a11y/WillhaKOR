"""S4 ETF 순유입 모멘텀 신호 (v15.0.0 실전 1%, 2026-12-10 사용자 승인).

규칙(백테스트: 설계 +0.61R·확인 +0.78R, 두 구간 90% CI 하한 > 0, 독립 재계산):
- Farside 현물 BTC ETF 거래일 D 순유입 합계 ≥ +threshold($M) → 롱, ≤ −threshold → 숏
- 진입: D 다음 날(달력) ET 08:30(v15.1.0, 이전 11시) 이후 시장가, 그 다음 날 11시까지 유효
  (백테스트 9·11·14시 진입 성과 같음, backtest-data obst_1211 O4 / 지연 0~24시간 모두 +)
- SL = 진입가 ∓ 1.5×ATR(4H ATR14) · TP 없음 · 트레일링 = 진입 후 최고(숏 최저) 4H 종가 ∓ 3×ATR · 최장 14일
- 같은 거래일 신호는 한 번만. 금액·자본은 쓰지 않는다(공개 저장소·텔레그램)
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def _n(x):
    return f"{x:,.0f}"


def window(date_str, entry_hour=11, valid_hour=None):
    """거래일 D → (진입 시작, 유효 끝) ET 타임스탬프.
    시작 = D+1 entry_hour시(8.5 = 08:30), 끝 = D+2 valid_hour시(없으면 시작 + 24시간)."""
    d = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=ET) + timedelta(days=1)
    h = float(entry_hour)
    start = d.replace(hour=int(h), minute=int(round((h - int(h)) * 60)))
    end = (d + timedelta(days=1)).replace(hour=int(valid_hour)) if valid_hour is not None else start + timedelta(hours=24)
    return int(start.timestamp()), int(end.timestamp())


def signal(etf, cfg):
    """flows['etf'] → {'date','total','side'} 또는 None."""
    sc = cfg or {}
    last = (etf or {}).get("last") or {}
    tot, date = last.get("total"), last.get("date")
    th = sc.get("threshold", 300)
    if tot is None or not date or abs(tot) < th:
        return None
    return {"date": date, "total": tot, "side": "롱" if tot > 0 else "숏"}


def provisional(etf):
    """직전 거래일 합계가 잠정인지: IBIT 칸만 비어 있으면(다른 날은 값 있음) 아직 집계 중으로 본다(2026-12-28). 표시용, 신호 규칙은 그대로."""
    e = etf or {}
    last = e.get("last") or {}
    return bool(last) and last.get("ibit") is None and any(
        d.get("ibit") is not None for d in e.get("days") or [] if d.get("date") != last.get("date"))


def message(sig, now_s, price, atr, cfg):
    sc = cfg or {}
    start, end = window(sig["date"], sc.get("entry_hour", 11), sc.get("valid_hour"))
    k = sc.get("sl_atr", 1.5)
    sl = price - k * atr if sig["side"] == "롱" else price + k * atr
    md = sig["date"][5:].replace("-", "/")
    when = (f"{datetime.fromtimestamp(start, ET).strftime('%m/%d %H:%M')} ET 이후 시장가 진입" if now_s < start
            else f"지금 시장가 진입 검토(유효 {datetime.fromtimestamp(end, ET).strftime('%m/%d %H:%M')} ET까지)")
    return "\n".join([
        f"⚡ ETF 신호 | {md} 순{'유입' if sig['total'] > 0 else '유출'} {sig['total']:+,.0f}M → {sig['side']}",
        f"현재: {_n(price)}",
        f"상황: 현물 ETF {md} 합계 {sig['total']:+,.1f}M (기준 ±{sc.get('threshold', 300)}M)" + (" · ⚠ 잠정(IBIT 미집계) · 진입 전 확정값 확인" if sig.get("prov") else ""),
        f"할 일: {when} · H3 보유 중이면 진입 안 함(H3 우선)",
        f"주문: 시장가 → 즉시 SL = 진입가 {'−' if sig['side'] == '롱' else '+'}{k:g}×ATR(지금 기준 {_n(sl)}) · TP 없음·트레일링 3×ATR · 최장 14일",
        "사이즈: 1회 위험 1%(서킷 브레이커 −10%면 절반) · 수량은 분석·계산 도구(grade S4)",
    ])


def run(flows, state, now_s, price, atr, cfg):
    """새 신호면 메시지 1개. 상태 state['etf_sig'] = 마지막 처리 거래일. 반환: (메시지 목록, 요약 dict)."""
    sc = cfg or {}
    info = {"enabled": bool(sc.get("enabled"))}
    sig = signal((flows or {}).get("etf"), sc)
    if sig:
        if provisional((flows or {}).get("etf")):
            sig["prov"] = True
        start, end = window(sig["date"], sc.get("entry_hour", 11), sc.get("valid_hour"))
        info.update({**sig, "valid_from": start, "valid_to": end})
    if not sc.get("enabled") or not sig or not atr or state.get("etf_sig") == sig["date"]:
        return [], info
    state["etf_sig"] = sig["date"]
    if now_s > end:                     # 너무 늦게 확인된 신호는 보내지 않는다(기록만)
        info["expired"] = True
        return [], info
    return [message(sig, now_s, price, atr, sc)], info


def render(info):
    if not info or not info.get("date"):
        return []
    f = lambda t: datetime.fromtimestamp(t, ET).strftime("%m/%d %H:%M")  # noqa: E731
    return [f"- S4 ETF 신호(실전 1%): {info['date'][5:].replace('-', '/')} {info['total']:+,.1f}M → {info['side']} · 진입 {f(info['valid_from'])}~{f(info['valid_to'])} ET"
            + (" · 늦게 확인돼 만료" if info.get("expired") else "")]
