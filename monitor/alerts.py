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
        fired.append(f"🔔 {r.get('note', rid)}\n조건: {typ} {lvl:,} · 현재 {ctx['price']:,.0f}")
    return fired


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
        push(f"funding{ctx['funding_bucket']}", f"⚠ 펀딩 극단 {ctx['funding']:+.4f}%/8h ({ctx['funding_bucket']}) — 리스크 점수 ③")
    if ctx.get("dvol_chg_pct") is not None and ctx["dvol_chg_pct"] >= cfg["dvol_spike_pct"]:
        push("dvol", f"⚠ DVOL 급등 {ctx['dvol']:.0f} (24h {ctx['dvol_chg_pct']:+.0f}%)")
    if ctx.get("move_4h_pct") is not None and abs(ctx["move_4h_pct"]) >= cfg["fast_move_pct"]:
        push("fast", f"⚠ 4시간 급변 {ctx['move_4h_pct']:+.1f}% · 현재 {ctx['price']:,.0f}")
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
