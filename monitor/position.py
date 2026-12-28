"""보유 포지션 30분 현황 알림 (2026-12-12).

진입 검토·단기·H3 신호 알림(plan에 entry·side가 있는 것)이 울리면 = 진입가 도달 → 매매 진행 중으로 보고
state.json `positions`에 저장한다. 이후 30분마다(:00·:30 실행) 현재가·수익률을 텔레그램으로 보낸다.

- 수익률: 가격 기준 % 와 레버리지 반영 %(증거금 대비) · qty가 있으면 대략 $ 손익(수수료·펀딩 제외)
- 종료: SL 도달 · 마지막 TP 도달(TP1만 있으면 TP1, TP2가 있으면 TP2) · 최장 보유일 경과 · alerts.yaml `position_close`
- 수동 등록: alerts.yaml 상위 `position:` {label, side, entry, sl, tp1, tp2, qty, leverage, id}
  (알림 없이 시장가로 들어간 재량 매매 등). 같은 id는 한 번만 등록, 추적 중에는 sl·tp1·tp2·qty 변경 반영
- 수면 시간(quiet_hours_et)에는 무음 발송
- 설정: config.yaml `position_report:` (enabled · interval_min · max_days · quiet_silent)
가격은 Coinbase 현물 기준이라 로빈후드 마크 가격과 약간 다를 수 있다.
"""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
TRACK_KINDS = ("진입 검토", "단기", "H3 신호")
DEFAULT_LEV = 5


def _n(x):
    return f"{float(x):,.0f}"


def _sign(side):
    return 1 if side == "롱" else -1


def _num(v):
    try:
        return None if v in (None, "", False) else float(v)
    except (TypeError, ValueError):
        return None


def _lev(plan):
    if _num(plan.get("leverage")):
        return _num(plan["leverage"])
    return 3 if "3배" in str(plan.get("order", "")) else DEFAULT_LEV


def _new_pos(pid, plan, side, entry, start_t, label=None):
    return {
        "id": pid, "label": label or plan.get("scenario") or pid, "side": side, "entry": float(entry),
        "sl": _num(plan.get("sl")), "tp1": _num(plan.get("tp1")), "tp2": _num(plan.get("tp2")),
        "qty": _num(plan.get("qty")), "lev": _lev(plan), "start_t": int(start_t),
        "slot": int(start_t) // 1800, "tp1_hit": False, "best": 0.0, "worst": 0.0,
    }


def _entry_for(rule, plan, ctx):
    """진입가: 4H 종가 확정형(시장가)이면 그 4H 종가, 아니면 plan.entry(지정가 도달)."""
    if str(rule.get("type", "")).startswith("close_4h") and "시장가" in str(plan.get("order", "")) and ctx.get("last_closed_4h"):
        return ctx["last_closed_4h"]["c"]
    return _num(plan.get("entry"))


def trackable(rule):
    from .alerts import alert_kind
    plan = rule.get("plan") or {}
    side = plan.get("side") or rule.get("side")
    return (alert_kind(rule) in TRACK_KINDS and side in ("롱", "숏") and _num(plan.get("entry"))
            and "보유" not in str(plan.get("order", "")))


def start(rules, fired_ids, state, ctx, now_s, backfill_hours=24):
    """울린 진입 알림을 보유 포지션으로 등록. 처음 실행(positions 키 없음)이면 최근 24시간 안에 울린 것도 등록."""
    first = "positions" not in state
    pos = state.setdefault("positions", {})
    closed = state.setdefault("positions_closed", [])
    fired = dict(state.get("fired") or {})
    for r in rules or []:
        rid = r.get("id")
        if not rid or rid in pos or rid in closed or not trackable(r):
            continue
        t = fired.get(rid)
        if rid in fired_ids:
            t = now_s
        elif not (first and t and now_s - t <= backfill_hours * 3600):
            continue
        plan = r.get("plan") or {}
        entry = _entry_for(r, plan, ctx) if t == now_s else _num(plan.get("entry"))
        if entry:
            pos[rid] = _new_pos(rid, plan, plan.get("side") or r.get("side"), entry, t)
    return pos


def manual(meta_pos, state, now_s):
    """alerts.yaml 상위 position(수동 등록)."""
    if not isinstance(meta_pos, dict) or meta_pos.get("side") not in ("롱", "숏") or not _num(meta_pos.get("entry")):
        return
    pos = state.setdefault("positions", {})
    pid = str(meta_pos.get("id") or f"manual-{meta_pos['side']}-{int(float(meta_pos['entry']))}")
    if pid in pos:   # 이미 추적 중이면 SL·TP·수량 변경을 반영(분석이 TP를 옮겼는데 예전 TP로 종료되던 문제, 12/14)
        p = pos[pid]
        for k in ("sl", "tp1", "tp2", "qty"):
            if k in meta_pos and _num(meta_pos.get(k)) != p.get(k):
                p[k] = _num(meta_pos.get(k))
                if k in ("tp1", "tp2"):
                    p["tp1_hit"] = False if k == "tp1" else p.get("tp1_hit", False)
        if meta_pos.get("label"):
            p["label"] = meta_pos["label"]
        return
    if pid in state.setdefault("positions_closed", []):
        return
    pos[pid] = _new_pos(pid, meta_pos, meta_pos["side"], meta_pos["entry"], now_s, meta_pos.get("label") or "재량(수동 등록)")


def _held(sec):
    h, m = divmod(int(sec) // 60, 60)
    return f"{h // 24}일 {h % 24}시간" if h >= 24 else (f"{h}시간 {m}분" if h else f"{m}분")


def _pnl(p, price):
    move = (price / p["entry"] - 1) * 100 * _sign(p["side"])
    usd = (price - p["entry"]) * _sign(p["side"]) * p["qty"] if p.get("qty") else None
    if usd is not None and p.get("tp1_hit") and p.get("tp2"):
        usd *= 0.7   # TP1 30% 익절 후 남은 70% 기준
    return move, usd


def _ret_line(p, price):
    move, usd = _pnl(p, price)
    s = f"수익률: {move:+.2f}% ({p['lev']:g}배 {move * p['lev']:+.1f}%)"
    if usd is not None:
        s += f" · 약 {'+' if usd >= 0 else '-'}${abs(usd):,.0f}"
    return s


def _dist(p, price, lvl):
    return f"{abs(lvl / price - 1) * 100:.1f}%"


def _headline(p, price, sl):
    """팝업(잠금 화면)에서 잘리지 않게 손익 금액을 맨 앞에 둔 짧은 제목(2026-12-28 사용자 지시)."""
    move, usd = _pnl(p, price)
    ret = f"{p['side']} {move * p['lev']:+.1f}%"
    o = [ret] if usd is None else [f"{'+' if usd >= 0 else '-'}${abs(usd):,.0f}", ret]
    if sl:
        o.append(f"SL까지 {_dist(p, price, sl)}")
    return "📊 " + " · ".join(o)


def log_title(m):
    """알림 기록(공개 저장소)용 첫 줄: 보유 현황은 금액을 뺀다."""
    return re.sub(r"^📊 [+-]\$[\d,]+ · ", "📊 보유 현황 | ", m.split("\n")[0])


def report(p, price, now_s, sl_now=None):
    sl = sl_now or p.get("sl")
    move, _ = _pnl(p, price)
    L = [_headline(p, price, sl),
         f"현재: {_n(price)} · 진입: {_n(p['entry'])} ({move:+.2f}%)"]
    o = []
    if sl:
        o.append(f"SL {_n(sl)}")
    if p.get("tp1") and not p.get("tp1_hit"):
        o.append(f"TP1 {_n(p['tp1'])}({_dist(p, price, p['tp1'])} 남음)")
    if p.get("tp2"):
        o.append(f"TP2 {_n(p['tp2'])}({_dist(p, price, p['tp2'])} 남음)")
    if o:
        L.append(" · ".join(o))
    L.append(f"보유 {_held(now_s - p['start_t'])} · 최고 {p['best'] * p['lev']:+.1f}% / 최저 {p['worst'] * p['lev']:+.1f}% ({p['lev']:g}배)")
    L.append(p["label"])
    return "\n".join(L)


def _end(p, why, price_at, now_s):
    L = [f"⏹ 보유 추적 종료 | {p['side']} · {p['label']}",
         f"상황: {why}",
         f"진입: {_n(p['entry'])} → {_n(price_at)} · 보유 {_held(now_s - p['start_t'])}",
         _ret_line(p, price_at),
         "할 일: 앱에서 체결·잔여 수량 확인 · 매매일지 기록"]
    return "\n".join(L)


def run(state, ctx, now_s, cfg, meta=None):
    """반환: [(텍스트, 무음)] — 제목 다음 줄에 현재가가 이미 들어 있다."""
    pc = cfg.get("position_report") or {}
    if not pc.get("enabled", True):
        return []
    meta = meta or {}
    manual(meta.get("position"), state, now_s)
    pos = state.setdefault("positions", {})
    closed = state.setdefault("positions_closed", [])
    price, hi, lo = ctx["price"], ctx["high_since_last"], ctx["low_since_last"]
    from .alerts import in_quiet_hours
    silent = bool(pc.get("quiet_silent", True)) and in_quiet_hours(now_s, cfg.get("quiet_hours_et"))
    interval = int(pc.get("interval_min", 30)) * 60
    close_req = {x.strip() for x in str(meta.get("position_close") or "").split(",") if x.strip()}
    close_all = bool(close_req & {"전체", "all"})
    trail = meta.get("trail") or {}
    out = []
    for pid in list(pos):
        p = pos[pid]
        s = _sign(p["side"])
        sl = p.get("sl")
        tr = state.get("trail") or {}
        if trail.get("side") == p["side"] and tr.get("sl"):   # H3 트레일링 SL이 있으면 이익 쪽 값 사용
            sl = tr["sl"] if sl is None else (max(sl, tr["sl"]) if s > 0 else min(sl, tr["sl"]))
        if p["start_t"] < now_s:   # 등록한 실행 이후부터 고·저가로 도달 판정
            fav, adv = (hi, lo) if s > 0 else (lo, hi)
            p["best"] = max(p["best"], (fav / p["entry"] - 1) * 100 * s)
            p["worst"] = min(p["worst"], (adv / p["entry"] - 1) * 100 * s)
            last_tp = p.get("tp2") or p.get("tp1")
            why = at = None
            if sl and (adv - sl) * s <= 0:
                why, at = f"SL {_n(sl)} 도달 추정 (15분 고·저가 기준)", sl
            elif last_tp and (fav - last_tp) * s >= 0:
                why, at = f"{'TP2' if p.get('tp2') else 'TP'} {_n(last_tp)} 도달 추정", last_tp
            elif p.get("tp1") and p.get("tp2") and not p["tp1_hit"] and (fav - p["tp1"]) * s >= 0:
                p["tp1_hit"] = True
                out.append(("\n".join([f"🎯 TP1 도달 | {p['side']} · {p['label']}", f"현재: {_n(price)}",
                                       f"상황: TP1 {_n(p['tp1'])} 도달 추정 (30% 익절)",
                                       "할 일: 남은 70% SL 유지·본전 이동 검토 · 30분 현황 계속"]), silent))
            if not why and (pid in close_req or close_all):
                why, at = "alerts.yaml position_close (청산 처리)", price
            if not why and now_s - p["start_t"] > float(pc.get("max_days", 14)) * 86400:
                why, at = f"최장 {pc.get('max_days', 14)}일 경과 — 추적만 종료", price
            if why:
                out.append((_end(p, why, at, now_s), False))
                closed.append(pid)
                del pos[pid]
                continue
        slot = now_s // interval
        if slot != p.get("slot") and now_s - p["start_t"] >= 600:
            p["slot"] = slot
            out.append((report(p, price, now_s, sl), silent))
    state["positions_closed"] = closed[-50:]
    return out


def render(state, price):
    pos = (state or {}).get("positions") or {}
    if not pos:
        return ["- 보유 추적: 없음"]
    L = []
    for p in pos.values():
        move, _ = _pnl(p, price)
        L.append(f"- 보유 추적: {p['side']} {p['label']} · 진입 {_n(p['entry'])} · SL {_n(p['sl']) if p.get('sl') else '-'}"
                 f" · 수익률 {move:+.2f}% ({p['lev']:g}배 {move * p['lev']:+.1f}%) · 시작 "
                 + datetime.fromtimestamp(p["start_t"], ET).strftime("%m/%d %H:%M") + " ET")
    return L
