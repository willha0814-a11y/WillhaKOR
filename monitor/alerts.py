"""알림 조건 평가와 텔레그램 전송."""
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

ET = ZoneInfo("America/New_York")
# combo(판단 전환) 알림 지표: ctx 키와 표시 이름·단위
COMBO_METRICS = {
    "close_4h": ("4H 종가", ""), "price": ("현재가", ""),
    "oi_agg_1h": ("합산 OI 1h", "%"), "oi_agg_4h": ("합산 OI 4h", "%"), "oi_agg_24h": ("합산 OI 24h", "%"),
    "cb_prem": ("CB 프리미엄(보정)", "%"), "cb_prem_raw": ("CB 프리미엄(보정 전)", "%"),
    "cme_ann": ("CME 베이시스 연", "%"), "funding": ("펀딩", "%"),
}


def parse_et(s):
    """'YYYY-MM-DD HH:MM'(ET) → epoch 초. 형식이 틀리면 None."""
    try:
        return int(datetime.strptime(str(s), "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp())
    except ValueError:
        return None


def combo_value(m, ctx):
    if m == "close_4h":
        l4 = ctx.get("last_closed_4h")
        return l4["c"] if l4 else None
    return ctx.get(m)


def combo_hit(conds, ctx, new4):
    """conds 모두 충족이면 True. 4H 종가 조건이 있으면 새 4H 마감 때만 판단, 값이 없으면 False."""
    if any(c.get("m") == "close_4h" for c in conds) and not new4:
        return False
    for c in conds:
        v = combo_value(c.get("m"), ctx)
        if v is None:
            return False
        if not (v > c["v"] if c.get("op") == "above" else v < c["v"]):
            return False
    return True


def combo_lines(conds, ctx):
    out = []
    for c in conds:
        name, unit = COMBO_METRICS.get(c.get("m"), (c.get("m"), ""))
        v = combo_value(c.get("m"), ctx)
        if v is None:
            continue
        out.append(f"{name} {v:+.2f}{unit}" if unit else f"{name} {v:,.0f}")
    return ("확인값: " + " · ".join(out)) if out else ""


def evaluate(rules, ctx, state, now_s, cooldown_h):
    """rules: alerts.yaml 목록, ctx: 현재 값, state: {'fired': {id: ts}, 'done': [ids]}"""
    fired = []
    for r in rules or []:
        rid = r.get("id")
        if not rid:
            continue
        exp = parse_et(r["expires"]) if r.get("expires") else None
        if rid in state.setdefault("done", []):
            # 울린 적 없이 만료만 됐던 id를 만료를 연장해 다시 등록하면 감시를 재개한다
            if exp and now_s < exp and rid not in state.get("fired", {}):
                state["done"].remove(rid)
            else:
                continue
        typ, lvl = r.get("type"), r.get("level")
        hit = False
        if exp and now_s >= exp:   # 자동 만료: 알림 없이 종료
            state["done"].append(rid)
            continue
        last4 = ctx.get("last_closed_4h")
        if "last_4h_t_seen" in state:
            new4 = last4 is not None and last4["t"] != state["last_4h_t_seen"]
        else:  # 첫 실행: 최근 45분 안에 마감한 4H봉만 판단
            new4 = last4 is not None and now_s - (last4["t"] + 14400) <= 2700
        if typ == "close_4h_above" and new4:
            hit = last4["c"] > lvl
        elif typ == "close_4h_below" and new4:
            hit = last4["c"] < lvl
        elif typ == "price_above":
            hit = ctx["high_since_last"] >= lvl
        elif typ == "price_below":
            hit = ctx["low_since_last"] <= lvl
        elif typ == "funding_below" and ctx.get("funding") is not None:
            hit = ctx["funding"] <= lvl
        elif typ == "funding_above" and ctx.get("funding") is not None:
            hit = ctx["funding"] >= lvl
        elif typ == "combo":
            hit = combo_hit(r.get("conds") or [], ctx, new4)
        if not hit:
            continue
        last = state.setdefault("fired", {}).get(rid)
        if last and now_s - last < cooldown_h * 3600:
            continue
        state["fired"][rid] = now_s
        if typ == "combo":   # 판단 전환 발동 기록(채점용, monitor/fliplog.py)
            d = 1 if str(rid).startswith("flip-up") else -1 if str(rid).startswith("flip-dn") else 0
            vals = {c.get("m"): combo_value(c.get("m"), ctx) for c in r.get("conds") or []}
            state.setdefault("flip_hits", []).append({"id": rid, "t": now_s, "price": ctx.get("price"),
                                                      "atr": ctx.get("atr4"), "dir": d, "vals": vals})
            state["flip_hits"] = state["flip_hits"][-300:]
        if r.get("once", True):
            state["done"].append(rid)
        fired.append(format_alert(r, ctx))
    return fired


TYPE_KO = {
    "close_4h_above": "4H 종가 {lv} 위 마감", "close_4h_below": "4H 종가 {lv} 아래 마감",
    "price_above": "{lv} 도달(상향)", "price_below": "{lv} 도달(하향)",
    "funding_above": "펀딩 {lv}%/8h 이상", "funding_below": "펀딩 {lv}%/8h 이하",
    "combo": "판단 전환 조건 충족(기준 {lv})",
}


def _n(x, d=0):
    try:
        return f"{float(x):,.{d}f}"
    except (TypeError, ValueError):
        return str(x)


def _pct(a, b):
    try:
        return f"{(float(a) / float(b) - 1) * 100:+.1f}%"
    except (TypeError, ValueError, ZeroDivisionError):
        return ""


def context_lines(ctx):
    L = [f"현재 {_n(ctx['price'])}"]
    l4 = ctx.get("last_closed_4h")
    if l4:
        L[0] += f" · 직전 4H 종가 {_n(l4['c'])} ({ctx.get('last4_et', '')})"
    extra = []
    if ctx.get("funding") is not None:
        extra.append(f"펀딩 {ctx['funding']:+.4f}% ({ctx.get('funding_bucket')})")
    if ctx.get("atr4"):
        extra.append(f"4H ATR {_n(ctx['atr4'])}")
    if ctx.get("dvol"):
        extra.append(f"DVOL {_n(ctx['dvol'])}")
    if extra:
        L.append(" · ".join(extra))
    return L


KIND_ICON = {"판단 전환": "🔄", "진입 검토": "🟢", "보유 정리": "🔴", "보유 관리": "🔴", "재평가": "🟡", "H3 신호": "⚡", "시장 경고": "⚠",
             "단기": "🔵"}
LEVERAGE = 5


def alert_kind(r):
    """알림 종류: alerts.yaml의 kind가 있으면 그대로, 없으면 내용으로 추정."""
    if r.get("kind") in KIND_ICON:
        return r["kind"]
    plan = r.get("plan") or {}
    if str(r.get("id", "")).startswith("h3-"):
        return "H3 신호"
    if "보유" in str(plan.get("order", "")):
        return "보유 정리"
    if plan.get("entry") and plan.get("side"):
        return "진입 검토"
    return "재평가"


def order_lines(plan):
    """주문·사이즈 줄 (기준 가격과 증거금만)."""
    L = []
    o = []
    if plan.get("entry") and plan.get("tp1"):
        o.append(f"진입 {_n(plan['entry'])}")
    elif plan.get("entry"):
        o.append("시장가" if "시장가" in str(plan.get("order", "")) else f"진입 {_n(plan['entry'])}")
    if plan.get("sl"):
        o.append(f"SL {_n(plan['sl'])}")
    if plan.get("tp1"):
        o.append(f"TP1 {_n(plan['tp1'])}(30%)")
    if plan.get("tp2"):
        o.append(f"TP2 {_n(plan['tp2'])}(70%)")
    elif plan.get("entry") and plan.get("sl") and not plan.get("tp1"):
        o.append("TP 없음·트레일링")
    if o and plan.get("entry"):
        if str(plan.get("scenario", "")).startswith("[단기]") and plan.get("tp1") and not plan.get("tp2"):
            o = [x.replace("(30%)", "(전량)") for x in o]
        L.append("주문: " + " · ".join(o))
    if plan.get("app"):
        L.append(f"앱 입력가: {plan['app']}")
    if plan.get("margin"):
        lev = plan.get("leverage") or (3 if "3배" in str(plan.get("order", "")) else LEVERAGE)
        L.append(f"사이즈: 증거금 ${_n(plan['margin'])} / {lev}배")
    return L


def format_alert(r, ctx):
    """텔레그램 알림: 종류 | 시나리오 / 상황 / 할 일 / 주문·사이즈(진입 관련만)."""
    typ, lvl = r.get("type"), r.get("level")
    lv = f"{lvl:+.4f}%/8h" if typ and typ.startswith("funding") else _n(lvl)
    plan = r.get("plan") or {}
    kind = alert_kind(r)
    title = plan.get("scenario") or r.get("id")
    side = plan.get("side") or r.get("side")
    if side in ("롱", "숏") and side not in str(title):
        title = f"{side} · {title}"
    situation = r.get("situation") or TYPE_KO.get(typ, typ).format(lv=lv)
    action = r.get("action") or r.get("note") or plan.get("order") or "다음 분석 확인"
    L = [f"{KIND_ICON[kind]} {kind} | {title}", f"상황: {situation}", f"할 일: {action}"]
    if typ == "combo":
        cl = combo_lines(r.get("conds") or [], ctx)
        if cl:
            L.append(cl)
    L += order_lines(plan)
    if plan.get("chase") and kind in ("진입 검토", "H3 신호", "단기"):
        L.append(f"추격 금지: {plan['chase']}")
    return "\n".join(L)


def short_announcements(rules, state, now_s):
    """단기(kind 단기, announce: true) 새 주문안을 모니터 다음 실행에 1회 바로 보냄.

    분석이 alerts.yaml에 쓴 단기 주문안을 사용자가 텔레그램에서 곧바로 지정가로 걸 수 있게 한다.
    조건 충족 알림(체결·무효화 등)과는 별개이며, 같은 id는 다시 보내지 않는다.
    """
    sent = state.setdefault("short_announced", [])
    out = []
    for r in rules or []:
        rid = r.get("id")
        if r.get("kind") != "단기" or not r.get("announce") or not rid or rid in sent:
            continue
        plan = r.get("plan") or {}
        L = [f"🔵 단기 | 새 주문안 · {plan.get('scenario') or rid}"]
        if r.get("situation"):
            L.append(f"상황: {r['situation']}")
        L.append(f"할 일: {r.get('action') or plan.get('order') or '앱에 지정가·SL·TP 동시 설정'}")
        L += order_lines(plan)
        if plan.get("invalid"):
            L.append(f"유효: {plan['invalid']}")
        if plan.get("chase"):
            L.append(f"추격 금지: {plan['chase']}")
        out.append("\n".join(L))
        sent.append(rid)
    state["short_announced"] = sent[-50:]
    return out


def warn(title, situation, action):
    return "\n".join([f"⚠ 시장 경고 | {title}", f"상황: {situation}", f"할 일: {action}"])


def h3_signal_alert(sg, night=False, label="H3", days=20):
    """추세 돌파 신호 즉시 알림(v14.0.0 H3 · v14.1.0 H3-S 롱 7일·H3-S숏 7일). night = 수면 시간(ET 23~07시) 마감 신호."""
    side = sg["side"]
    word = "최고가" if side == "롱" else "최저가"
    L = [f"⚡ {label} 신호 | {days}일 {'돌파 롱' if side == '롱' else '이탈 숏'}",
         f"상황: 4H 종가 {_n(sg['close'])}이 {days}일 {word} {_n(sg['level'])} {'돌파' if side == '롱' else '이탈'}"]
    if sg.get("skip"):
        L.append("할 일: 진입 안 함 (SL 거리 12% 초과 → 건너뜀)")
    else:
        when = "밤 신호 → 08:30 분석에서 추격 한계 안이면 진입" if night else "지금 시장가 진입 검토(신호 후 4시간 유효)"
        L.append(f"할 일: {when}")
        lev = " · 앱 레버리지 3배로 변경 후 진입" if sg.get("leverage") == 3 else ""
        L.append(f"주문: 시장가 → 즉시 SL {_n(sg['sl'])} · TP 없음·트레일링{lev}")
        L.append(f"추격 금지: {_n(sg['chase_limit'])} {'위' if side == '롱' else '아래'}면 진입하지 않기")
    return "\n".join(L)


def h3_add_alert(sg, cur_sl, entry, ok, n_done, max_adds, mode="섀도", reason=""):
    """H3 불타기(v15.1.0 섀도): H3 보유 중 같은 방향 H3 신호. ok = 트레일링 SL이 진입가 이상(본전)·횟수 여유."""
    side, s = sg["side"], (1 if sg["side"] == "롱" else -1)
    new_sl = max(cur_sl, sg["sl"]) if s > 0 else min(cur_sl, sg["sl"])
    L = [f"⚡ H3+ 불타기({mode}) | 보유 {side} 중 20일 {'돌파' if s > 0 else '이탈'} 재신호",
         f"상황: 4H 종가 {_n(sg['close'])} · 현재 SL {_n(cur_sl)} · 진입가 {_n(entry) if entry else '미확인'} · 추가 {n_done}/{max_adds}회"]
    if not ok:
        L.append(f"할 일: 추가 없음 ({reason}) · 기존 H3 그대로 보유")
    elif mode == "섀도":
        L.append("할 일: 섀도 기록만(실전 아님) · 기존 H3 그대로 보유")
        L.append(f"가정: 1단위(1회 위험 2%) 추가 · 전체 SL {_n(new_sl)}로 통일(추가분 2×ATR)")
    else:
        L.append(f"할 일: 시장가 1단위 추가(1회 위험 2%) → 즉시 전체 수량 SL {_n(new_sl)}로 재설정")
    return "\n".join(L)


def trail_alert(label, side, old_sl, new_sl, ext_close, price):
    """보유 추세 포지션 트레일링 SL 이동 알림(v14.0.0)."""
    return "\n".join([
        f"🔁 보유 관리 | {label} {side} 트레일링 SL",
        f"현재: {_n(price)}",
        f"상황: 4H 마감 기준 {'최고' if side == '롱' else '최저'} 종가 {_n(ext_close)} → 새 SL {_n(new_sl)} (이전 {_n(old_sl)})",
        f"할 일: 앱 SL을 {_n(new_sl)}로 수정 (이익 쪽으로만)"])


def in_quiet_hours(now_s, qh):
    """qh = [시작시, 끝시] ET. 시작 > 끝이면 자정을 넘는 구간(예: 23~7)."""
    if not qh:
        return False
    from datetime import datetime
    from zoneinfo import ZoneInfo
    h = datetime.fromtimestamp(now_s, ZoneInfo("America/New_York")).hour
    s, e = qh
    return (s <= h or h < e) if s > e else (s <= h < e)


def system_alerts(ctx, state, now_s, cfg):
    """설정 없이 자동으로 보내는 경고 (같은 종류는 쿨다운)."""
    msgs = []

    def push(key, text):
        last = state.setdefault("sys", {}).get(key)
        if last and now_s - last < cfg["alert_cooldown_hours"] * 3600:
            return
        state["sys"][key] = now_s
        msgs.append(text)

    fb = ctx.get("funding_bucket")
    if fb in ("≤p1", "≥p99"):
        short = fb == "≤p1"
        push(f"funding{fb}", warn(f"펀딩 극단 ({'숏' if short else '롱'} 쏠림)",
                                  f"{'숏' if short else '롱'} 포지션 과열, 급{'반등' if short else '락'} 위험",
                                  f"{'숏' if short else '롱'} 보유 중이면 SL 확인 · 신규 {'숏' if short else '롱'} 추격 주의"))
    if ctx.get("dvol_chg_pct") is not None and ctx["dvol_chg_pct"] >= cfg["dvol_spike_pct"]:
        push("dvol", warn("DVOL 급등", f"변동성 급확대 (24시간 {ctx['dvol_chg_pct']:+.0f}%)",
                          "보유 포지션 SL·청산가 확인 · 신규 진입은 다음 분석 확인 후"))
    if ctx.get("move_4h_pct") is not None and abs(ctx["move_4h_pct"]) >= cfg["fast_move_pct"]:
        push("fast", warn("4시간 급변", f"4시간 동안 {ctx['move_4h_pct']:+.1f}% {'급등' if ctx['move_4h_pct'] > 0 else '급락'}",
                          "보유 포지션 SL·청산가 확인"))
    r15, nl = ctx.get("rsi15"), ctx.get("near_level")
    if cfg.get("rsi_alert") and r15 is not None and nl and not in_quiet_hours(now_s, cfg.get("quiet_hours_et")):
        lo, hi = cfg.get("rsi_alert_low", 30), cfg.get("rsi_alert_high", 70)
        side = "low" if r15 <= lo else "high" if r15 >= hi else None
        if side:
            r1 = ctx.get("rsi1h")
            push(f"rsi_{side}", "\n".join([
                f"🔔 RSI 극단 | 15분 RSI {r15:.0f}{' (과매도)' if side == 'low' else ' (과매수)'} · 레벨 {nl['price']:,} 근접",
                f"상황: 레벨까지 {nl['dist_atr']:+.1f}×ATR(터치 {nl['touches']}회)"
                + (f" · 1H RSI {r1:.0f}" if r1 is not None else ""),
                "할 일: 차트 확인(지지·저항 반응, 다이버전스) · 미리 건 주문·SL 확인 · 추격 금지, 매매는 분석 기준으로",
            ]))
    gts, stale_h = ctx.get("alerts_generated_ts"), cfg.get("analysis_stale_hours", 13.5)
    if isinstance(gts, int) and now_s - gts > stale_h * 3600:
        push("stale", warn("분석 누락", f"마지막 분석 반영 후 {(now_s - gts) / 3600:.0f}시간 경과 (예약 분석 실패 또는 지연)",
                           "Claude 앱에서 데일리 분석 실행 기록 확인 · 필요하면 수동 실행 요청 · 기존 지정가·SL은 앱에서 직접 확인"))
    if ctx.get("errors"):
        state["err_runs"] = state.get("err_runs", 0) + 1
        if state["err_runs"] >= 3:
            push("errors", warn("데이터 조회 실패", "3회 연속 일부 데이터 수집 실패: " + ", ".join(ctx["errors"])[:120],
                                "계속되면 Claude에게 알리기"))
    else:
        state["err_runs"] = 0
    return msgs


def telegram(text, silent=False):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("[telegram 미설정] " + text.replace("\n", " | "))
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text, "disable_web_page_preview": True, "disable_notification": bool(silent)},
            timeout=15,
        )
        ok = r.ok and r.json().get("ok")
        if not ok:
            print("telegram 실패:", r.status_code, r.text[:200])
        return bool(ok)
    except Exception as e:  # noqa: BLE001
        print("telegram 오류:", e)
        return False
