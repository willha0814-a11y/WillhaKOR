"""예고 알림·예고 종료·밤사이 요약 (2026-12 텔레그램 양식).

- 예고(⏳): 4H 종가 확정형 알림(close_4h_above/below)의 레벨을 30분봉 종가가 버퍼(0.2×ATR) 넘게 넘으면
  4H 마감 전에 미리 알린다. 진입·청산 판단은 여전히 4H 확정 알림 기준.
- 대상: 보유 정리(항상) · 진입 검토(탐색 제외) · H3 신호(섀도 제외). 재평가는 제외.
  alerts.yaml 항목에 preview: true/false가 있으면 그것을 따른다.
- 레벨(알림 id)당 예고 1회, 24시간 최대 max_per_day건(보유 정리는 상한 예외).
- 예고 후 4H가 마감되면: 확정이면 기존 확정 알림이 가고, 미확정이면 ✖ 예고 종료를 보낸다.
- 예고·예고 종료는 무음. 수면 시간에는 보내지 않고 밤사이 요약(🌙, 매일 night_summary_hour ET)에 모은다.
  예외: 보유 정리 예고는 수면 시간에도 소리 있게 보낸다.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from .alerts import _n, alert_kind, in_quiet_hours

ET = ZoneInfo("America/New_York")
H4 = 14400
DAY = 86400


def _et(ts, fmt="%H:%M"):
    return datetime.fromtimestamp(ts, ET).strftime(fmt)


def eligible(r):
    if "preview" in r:
        return bool(r["preview"])
    if r.get("type") not in ("close_4h_above", "close_4h_below"):
        return False
    kind = alert_kind(r)
    plan = r.get("plan") or {}
    text = f"{plan.get('scenario', '')} {r.get('action', '')} {r.get('note', '')}"
    if kind == "보유 정리":
        return True
    if kind in ("진입 검토", "H3 신호"):
        return "탐색" not in text and "섀도" not in text and "진입 안 함" not in text
    return False


def _title(r):
    plan = r.get("plan") or {}
    return plan.get("scenario") or r.get("id")


def preview_msg(r, bar30, close4_end):
    above = r["type"].endswith("above")
    lv = _n(r["level"])
    kind = alert_kind(r)
    hhmm = _et(close4_end)
    plan = r.get("plan") or {}
    sit = f"30분봉 종가 {_n(bar30['c'])}이 {lv} {'위로' if above else '아래로'} 마감 (4H 미확정)"
    if kind == "보유 정리":
        sl = f" {_n(plan['sl'])}" if plan.get("sl") else ""
        act = f"앱에 SL{sl}이 걸려 있는지 확인 · {hhmm} ET 4H 마감 확인"
        head = f"⏳ 예고 | {_title(r)} 위험"
    else:
        act = f"진입 금지 · {hhmm} ET 4H 마감 확인 대기, 주문 준비만"
        head = f"⏳ 예고 | {_title(r)}"
    return "\n".join([head, f"상황: {sit}", f"할 일: {act}"])


def end_msg(p, close4):
    above = p["dir"] == "above"
    return "\n".join([
        f"✖ 예고 종료 | {_n(p['level'])} {'돌파' if above else '이탈'} 실패",
        f"상황: 4H 종가 {_n(close4)}으로 미확정 · {'진입 없음' if p['kind'] != '보유 정리' else '보유 유지(SL 그대로)'}",
    ])


def run(rules, b30, done4, atr4, state, now_s, cfg, fired_now):
    """반환: [(텍스트, silent)] — main에서 현재가 줄·시각을 붙여 보낸다.
    fired_now: 이번 실행에 확정 알림이 나간 알림 id 집합."""
    pc = cfg.get("preview") or {}
    if not pc.get("enabled"):
        return []
    st = state.setdefault("preview", {"pending": {}, "sent": [], "done": []})
    quiet = in_quiet_hours(now_s, cfg.get("quiet_hours_et"))
    night = state.setdefault("night", {"previews": 0, "confirmed": [], "failed": 0})
    out = []

    def emit(text, holding=False):
        if quiet and not holding:
            return False
        out.append((text, not holding))
        return True

    # 1) 4H 마감으로 결론 난 예고 정리
    last4 = done4[-1] if done4 else None
    for rid, p in list(st["pending"].items()):
        if not last4 or last4["t"] + H4 < p["close4_end"]:
            continue
        bar = next((b for b in done4 if b["t"] + H4 == p["close4_end"]), last4)
        ok = bar["c"] > p["level"] if p["dir"] == "above" else bar["c"] < p["level"]
        del st["pending"][rid]
        if ok and rid in fired_now:
            continue  # 확정 알림이 이미 나감
        if ok:
            emit("\n".join([f"✅ 예고 확정 | {_n(p['level'])} {'돌파' if p['dir'] == 'above' else '이탈'}",
                            f"상황: 4H 종가 {_n(bar['c'])} 확정 · 알림 목록에서 빠져 있음",
                            "할 일: 다음 분석 확인"]))
        else:
            if quiet:
                night["failed"] += 1
            emit(end_msg(p, bar["c"]))

    # 2) 새로 마감한 30분봉으로 예고 판정
    done30 = [b for b in b30 if b.get("done")]
    seen = state.get("last_30m_t_seen")
    new30 = [b for b in done30 if seen is None or b["t"] > seen]
    if seen is None:
        new30 = new30[-1:]
    if done30:
        state["last_30m_t_seen"] = done30[-1]["t"]
    if not atr4 or not new30:
        return out
    buf = pc.get("buffer_atr", 0.2) * atr4
    st["sent"] = [t for t in st["sent"] if now_s - t < DAY]
    for b in new30:
        end30 = b["t"] + 1800
        if end30 % H4 == 0:
            continue  # 4H 마감과 같은 시각 → 4H 확정 알림이 판단
        close4_end = end30 - end30 % H4 + H4
        for r in rules or []:
            rid = r.get("id")
            if not rid or rid in st["done"] or rid in state.get("done", []) or not eligible(r):
                continue
            above = str(r.get("type", "")).endswith("above")
            lvl = r.get("level")
            if lvl is None or not (b["c"] > lvl + buf if above else b["c"] < lvl - buf):
                continue
            holding = alert_kind(r) == "보유 정리"
            if not holding and len(st["sent"]) >= pc.get("max_per_day", 6):
                continue
            st["done"].append(rid)
            st["pending"][rid] = {"level": lvl, "dir": "above" if above else "below",
                                  "close4_end": close4_end, "kind": alert_kind(r), "t": now_s}
            if not holding:
                st["sent"].append(now_s)
            if quiet and not holding:
                night["previews"] += 1
            emit(preview_msg(r, b, close4_end), holding)
    active = {r.get("id") for r in rules or []}
    st["done"] = [x for x in st["done"] if x in active or x in st["pending"]][-50:]
    return out


def note_confirmed(state, now_s, cfg, titles):
    """수면 시간에 나간 확정 알림 제목을 밤사이 요약용으로 기록."""
    if in_quiet_hours(now_s, cfg.get("quiet_hours_et")) and titles:
        state.setdefault("night", {"previews": 0, "confirmed": [], "failed": 0})["confirmed"] += titles


def night_summary(state, now_s, cfg, c1h, price, rules):
    """매일 night_summary_hour(ET) 첫 실행에 1회. 반환: 텍스트 또는 None."""
    pc = cfg.get("preview") or {}
    hour = pc.get("night_summary_hour")
    qh = cfg.get("quiet_hours_et")
    if hour is None or not qh:
        return None
    d = datetime.fromtimestamp(now_s, ET)
    today = d.strftime("%Y-%m-%d")
    if not (hour <= d.hour < hour + 3) or state.get("night_sent") == today:  # 07~10시 사이 첫 실행 1회
        return None
    state["night_sent"] = today
    n = state.get("night") or {"previews": 0, "confirmed": [], "failed": 0}
    state["night"] = {"previews": 0, "confirmed": [], "failed": 0}
    start = d.replace(hour=qh[0], minute=0, second=0, microsecond=0)
    start_s = int(start.timestamp()) - (DAY if qh[0] > hour else 0)
    win = [c for c in c1h if c["t"] >= start_s]
    rng = f" · 밤사이 범위 {_n(min(c['l'] for c in win))}~{_n(max(c['h'] for c in win))}" if win else ""
    conf = n["confirmed"]
    conf_txt = f"확정 {len(conf)}건" + (f"({', '.join(conf[:3])})" if conf else "")
    hold = any(alert_kind(r) in ("보유 정리", "보유 관리") for r in rules or [])
    return "\n".join([
        f"🌙 밤사이 요약 ({qh[0]:02d}:00~{hour:02d}:00 ET)",
        f"현재: {_n(price)}{rng}",
        f"예고 {n['previews']}건 · {conf_txt} · 실패 {n['failed']}건",
        f"보유: {'있음(알림 기준)' if hold else '없음(알림 기준)'} · 다음 분석 08:30",
    ])
