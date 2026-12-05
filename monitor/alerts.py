"""알림 조건 평가와 텔레그램 전송."""
import os

import requests


def evaluate(rules, ctx, state, now_s, cooldown_h):
    """rules: alerts.yaml 목록, ctx: 현재 값, state: {'fired': {id: ts}, 'done': [ids]}"""
    fired = []
    for r in rules or []:
        rid = r.get("id")
        if not rid or rid in state.setdefault("done", []):
            continue
        typ, lvl = r.get("type"), r.get("level")
        hit = False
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
        if not hit:
            continue
        last = state.setdefault("fired", {}).get(rid)
        if last and now_s - last < cooldown_h * 3600:
            continue
        state["fired"][rid] = now_s
        if r.get("once", True):
            state["done"].append(rid)
        fired.append(format_alert(r, ctx))
    return fired


TYPE_KO = {
    "close_4h_above": "4H 종가 {lv} 위 마감", "close_4h_below": "4H 종가 {lv} 아래 마감",
    "price_above": "{lv} 도달(상향)", "price_below": "{lv} 도달(하향)",
    "funding_above": "펀딩 {lv}%/8h 이상", "funding_below": "펀딩 {lv}%/8h 이하",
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


def format_alert(r, ctx):
    typ, lvl = r.get("type"), r.get("level")
    lv = f"{lvl:+.4f}" if typ and typ.startswith("funding") else _n(lvl)
    plan = r.get("plan") or {}
    title = plan.get("scenario") or r.get("id")
    L = [f"🔔 [{title}] {TYPE_KO.get(typ, typ).format(lv=lv)}"]
    if r.get("note"):
        L.append(f"→ {r['note']}")
    L += context_lines(ctx)
    if plan:
        L.append(f"━━ 매매안 ({plan.get('as_of', '분석 시각 미기재')} 분석) ━━")
        if plan.get("side") or plan.get("order"):
            L.append(f"{plan.get('side', '')} · {plan.get('order', '')}".strip(" ·"))
        e = plan.get("entry")
        if e:
            L.append(f"진입 {_n(e)} (현재가는 진입가 대비 {_pct(ctx['price'], e)})")
        if plan.get("sl"):
            L.append(f"SL {_n(plan['sl'])} ({_pct(plan['sl'], e)})")
        tps = []
        if plan.get("tp1"):
            tps.append(f"TP1 {_n(plan['tp1'])} 30% ({_pct(plan['tp1'], e)})")
        if plan.get("tp2"):
            tps.append(f"TP2 {_n(plan['tp2'])} 70% ({_pct(plan['tp2'], e)})")
        if tps:
            L.append(" / ".join(tps))
        size = []
        if plan.get("qty"):
            size.append(f"수량 {plan['qty']} BTC")
        if plan.get("margin"):
            size.append(f"증거금 ${_n(plan['margin'])}")
        if plan.get("risk"):
            size.append(f"손실 −${_n(plan['risk'])}")
        if plan.get("rr"):
            size.append(f"가중 손익비 {plan['rr']}")
        if size:
            L.append(" · ".join(size))
        if plan.get("app"):
            L.append(f"앱 입력가: {plan['app']}")
        if plan.get("invalid"):
            L.append(f"무효: {plan['invalid']}")
        if plan.get("chase"):
            L.append(f"추격 금지: {plan['chase']}")
        L.append("✅ 체결 즉시 TP·SL · 5x 격리 · 수량 바뀌면 TP·SL 재설정")
    return "\n".join(L)


def system_alerts(ctx, state, now_s, cfg):
    """설정 없이 자동으로 보내는 경고 (같은 종류는 쿨다운)."""
    msgs = []

    def push(key, text):
        last = state.setdefault("sys", {}).get(key)
        if last and now_s - last < cfg["alert_cooldown_hours"] * 3600:
            return
        state["sys"][key] = now_s
        msgs.append(text)

    if ctx.get("funding_bucket") in ("≤p1", "≥p99"):
        push(f"funding{ctx['funding_bucket']}", "\n".join([f"⚠ 펀딩 극단 {ctx['funding']:+.4f}%/8h ({ctx['funding_bucket']}) — 리스크 점수 ③"] + context_lines(ctx)))
    if ctx.get("dvol_chg_pct") is not None and ctx["dvol_chg_pct"] >= cfg["dvol_spike_pct"]:
        push("dvol", "\n".join([f"⚠ DVOL 급등 {ctx['dvol']:.0f} (24h {ctx['dvol_chg_pct']:+.0f}%) — 변동성 확대, 크기 주의"] + context_lines(ctx)))
    if ctx.get("move_4h_pct") is not None and abs(ctx["move_4h_pct"]) >= cfg["fast_move_pct"]:
        push("fast", "\n".join([f"⚠ 4시간 급변 {ctx['move_4h_pct']:+.1f}% — 보유 포지션 SL·청산가 확인"] + context_lines(ctx)))
    if ctx.get("errors"):
        state["err_runs"] = state.get("err_runs", 0) + 1
        if state["err_runs"] >= 3:
            push("errors", "⚠ 데이터 조회 3회 연속 일부 실패: " + ", ".join(ctx["errors"]))
    else:
        state["err_runs"] = 0
    return msgs


def telegram(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("[telegram 미설정] " + text.replace("\n", " | "))
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text, "disable_web_page_preview": True},
            timeout=15,
        )
        ok = r.ok and r.json().get("ok")
        if not ok:
            print("telegram 실패:", r.status_code, r.text[:200])
        return bool(ok)
    except Exception as e:  # noqa: BLE001
        print("telegram 오류:", e)
        return False
