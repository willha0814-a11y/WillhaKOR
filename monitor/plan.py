"""Claude 분석용 계산 도구 (인터넷 없이 저장소 파일만 읽음).

사용법 (저장소 폴더에서):
  python -m monitor.plan plan  입력.json   # 시나리오 수량·증거금·손익비·기준 EV·필터 점검
  python -m monitor.plan h3                # H3 20일 범위·최근 신호
  python -m monitor.plan h3 --side 롱 --entry-time "2026-12-05 15:00" --prev-sl 41000   # 보유 H3 트레일링 SL
  python -m monitor.plan alerts 알림.json  # alerts.yaml 검사 후 덮어쓰기
  python -m monitor.plan verify 검증.json  # 분석로그 행별 진입 도달·Q·R(ATR배)·SL/TP 첫 도달 (1H 봉)
  python -m monitor.plan exits 출구.json   # 같은 진입·SL로 출구 방식별 R 비교 (E0·E2·E3·E4, 일요일 H4)
  python -m monitor.plan structure         # 요약의 자동 구조 계산(추세선·다이버전스·트랩·장애물 점수) 출력
옵션 --json: 사람이 읽는 표 대신 JSON 출력.
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import alerts as al
from . import calc

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")


def et(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%m/%d %H:%M")


def load(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def cfg():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def n0(x):
    return "-" if x is None else f"{x:,.0f}"


# ---------------- plan ----------------

def run_plan(inp, summary):
    c = cfg()
    atr = inp.get("atr") or summary.get("atr4")
    funding = inp.get("funding_8h_pct", summary.get("funding_8h_pct"))
    basis = summary.get("basis_usd") or 0
    offset = basis + (inp.get("b18_usd") or 0)
    capital, peak = inp["capital"], inp.get("peak", inp["capital"])
    fee = inp.get("fee_pct", calc.FEE_PCT)
    res = []
    for sc in inp["scenarios"]:
        g = sc.get("grade", "정규")
        risk, dd, notes = calc.applied_risk_pct(
            g, capital, peak, sc.get("confirmed_group", False), inp.get("cooldown", False), inp.get("h3_pct"),
            inp.get("cb_active", False))
        risk = sc.get("risk_pct", risk)
        stage = sc.get("risk_stage", "보통")
        cap = calc.MARGIN_CAP[stage]
        slip = sc.get("slip_pct", inp.get("slip_pct", calc.SLIP_PCT))
        e, sl = sc["entry"], sc["sl"]
        lev = sc.get("leverage", calc.LEVERAGE)
        sz = calc.size(capital, risk, e, sl, cap, slip, fee, lev)
        if g in ("단기", "S3"):  # TP 1개(전량): tp1만 쓰고 tp2는 무시
            sc = {**sc, "tp2": None}
            ev = calc.evaluate_single(sc["side"], e, sl, sc["tp1"], slip, fee, funding,
                                      c.get("funding_pct"), calc.HOLD_DAYS[g])
        else:
            ev = calc.evaluate(sc["side"], e, sl, sc.get("tp1"), sc.get("tp2"), slip, fee, funding,
                               c.get("funding_pct"), calc.HOLD_DAYS.get(g, calc.HOLD_DAYS["default"]))
        bad = calc.checks(g, sc["side"], e, sl, sc.get("tp1"), atr, ev, sz)
        if risk == 0:
            bad.append("신규 진입 중지 상태")
        app = None
        if e and abs(offset) / e * 100 >= 0.3:
            app = {k: calc.app_price(sc[k], offset) for k in ("entry", "sl", "tp1", "tp2") if sc.get(k)}
        res.append({
            "name": sc.get("name", g), "grade": g, "side": sc["side"], "entry": e, "sl": sl,
            "tp1": sc.get("tp1"), "tp2": sc.get("tp2"), "risk_pct": risk, "dd_pct": dd, "notes": notes,
            "margin_cap_pct": cap, "sl_atr": abs(e - sl) / atr if atr else None,
            **{k: v for k, v in sz.items() if k != "sl_pct"}, **ev,
            "liq": calc.liq_price(e, sc["side"], lev), "app": app, "fail": bad,
        })
    total = (inp.get("open_risk_usd") or 0)
    limit = capital * max([r["risk_pct"] for r in res] + [0]) / 100
    return {"atr": atr, "funding_8h_pct": funding, "app_offset_usd": offset,
            "app_offset_pct": offset / summary["price"] * 100 if summary.get("price") else None,
            "open_risk_usd": total, "total_risk_limit_usd": limit, "scenarios": res}


def fmt_plan(out):
    S = out["scenarios"]
    rows = [
        ("등급·방향", lambda r: f"{r['grade']} {r['side']}"),
        ("진입", lambda r: n0(r["entry"])),
        ("SL", lambda r: f"{n0(r['sl'])} ({r['sl_pct']:.2f}%, {r['sl_atr']:.1f}×ATR)" if r["sl_atr"] else n0(r["sl"])),
        ("TP1(30%)", lambda r: f"{n0(r['tp1'])} (+{r['tp1_pct']:.2f}%)" if r.get("tp1") else "-"),
        ("TP2(70%)", lambda r: f"{n0(r['tp2'])} (+{r['tp2_pct']:.2f}%)" if r.get("tp2") else "-"),
        ("가중 손익비", lambda r: f"{r['rr']:.2f}" if r.get("rr") is not None else "-"),
        ("p1·기준 EV", lambda r: f"{r['p1']*100:.0f}% · {r['ev_R']:+.2f}R" if r.get("p1") is not None else "-"),
        ("펀딩 반영 EV", lambda r: f"{r['ev_net_R']:+.2f}R (펀딩 −{r['funding_cost_R']:.2f}R)" if r.get("ev_net_R") is not None else f"펀딩 −{r['funding_cost_R']:.2f}R"),
        ("적용 위험", lambda r: f"{r['risk_pct']:g}%" + (f" ({'; '.join(r['notes'])})" if r["notes"] else "")),
        ("손실", lambda r: f"${r['loss']:,.2f} ({r['risk_pct_actual']:.2f}%)"),
        ("증거금", lambda r: f"${r['margin']:,.0f} ({r['margin_pct']:.0f}%/상한 {r['margin_cap_pct']}%)" + (" 상한 적용" if r["capped"] else "")),
        ("수량", lambda r: f"{r['qty']:.4f} BTC"),
        ("청산가", lambda r: n0(r["liq"])),
        ("앱 입력가", lambda r: " / ".join(f"{k} {v:,}" for k, v in r["app"].items()) if r["app"] else "보정 불필요"),
        ("점검", lambda r: "통과" if not r["fail"] else " · ".join(r["fail"])),
    ]
    L = ["| 항목 | " + " | ".join(r["name"] for r in S) + " |", "|---|" + "---|" * len(S)]
    for name, f in rows:
        L.append(f"| {name} | " + " | ".join(f(r) for r in S) + " |")
    L.append(f"\n* ATR {n0(out['atr'])} · 펀딩 {out['funding_8h_pct']}%/8h · 앱 보정 {out['app_offset_usd']:+.0f}$"
             + (f" ({out['app_offset_pct']:+.2f}%)" if out["app_offset_pct"] is not None else "")
             + f" · 보유 위험 ${out['open_risk_usd']:,.0f} / 총 위험 한도 ${out['total_risk_limit_usd']:,.0f}")
    return "\n".join(L)


# ---------------- h3 ----------------

def parse_et(s):
    if re.fullmatch(r"\d{9,}", str(s)):
        return int(s)
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp())


def run_h3(args, bars):
    c = cfg()
    cur, sig = calc.h3_state(bars, c.get("h3_lookback_bars", 120))
    out = {"current": cur, "signals_recent": sig[-3:]}
    if args.side and args.entry_time:
        out["trail"] = calc.h3_trail(bars, parse_et(args.entry_time), args.side, args.prev_sl)
    return out


def fmt_h3(o, price=None):
    L = []
    c = o["current"]
    if not c:
        return "H3: 4H 봉 부족(120개 미만)"
    a = c["atr"]
    d = (lambda lv: f" ({(lv - price) / a:+.1f}×ATR)") if price and a else (lambda lv: "")
    L.append(f"H3 20일 최고 {n0(c['hi20'])}{d(c['hi20'])} / 최저 {n0(c['lo20'])}{d(c['lo20'])} · ATR {n0(a)} · 기준 {et(c['last_t'])} 시작 봉")
    for s in o["signals_recent"]:
        L.append(f"- 신호 {et(s['t'] + 14400)} 마감 {s['side']} 종가 {n0(s['close'])} (레벨 {n0(s['level'])}) · SL {n0(s['sl'])} ({s['sl_pct']:.1f}%)"
                 + (" · SL 12% 초과 건너뜀" if s["skip"] else (" · 레버리지 3배" if s.get("leverage") == 3 else ""))
                 + f" · 추격 한계 {n0(s['chase_limit'])} · 유효 ~{et(s['valid_until'])}")
    if not o["signals_recent"]:
        L.append("- 신호 기록 없음")
    t = o.get("trail")
    if t:
        L.append(f"- 트레일링 SL {n0(t['sl'])}" + (" (변경)" if t.get("moved") else " (유지)")
                 + (f" · 기준 종가 {n0(t['extreme_close'])} · 만기 {et(t['expiry_t'])}" if t.get("extreme_close") else f" · {t.get('note', '')}"))
    return "\n".join(L)


# ---------------- alerts ----------------

TYPES = {"close_4h_above", "close_4h_below", "price_above", "price_below", "funding_above", "funding_below", "combo"}
PLAN_KEYS = {"scenario", "side", "order", "entry", "sl", "tp1", "tp2", "qty", "margin", "risk", "rr",
             "app", "invalid", "chase", "as_of", "note", "leverage"}
SIDES = ("롱", "숏")  # 알림 상위 side: 진입 방향(plan 없는 재평가 알림도 제목에 방향 표시)
KINDS = {"판단 전환", "진입 검토", "보유 정리", "보유 관리", "재평가", "H3 신호", "시장 경고", "단기"}
HEADER = """# 알림 목록 — Claude 분석이 monitor.plan alerts로 작성 (손으로 고쳐도 됨)
# type: close_4h_above / close_4h_below (4H 종가 기준) · price_above / price_below (15분 안에 감지)
#       funding_above / funding_below (Deribit 펀딩 %/8h)
# once: true → 한 번 울리면 끝 / false → 조건이 계속되면 4시간마다 다시
# kind: 진입 검토 / 보유 정리 / 보유 관리 / 재평가 / H3 신호 / 단기 · situation: 상황 · action: 할 일 (텔레그램 문구)
# side: (선택) 롱 / 숏 — 이 알림이 검토하는 진입 방향, 텔레그램 제목에 표시(plan.side가 있으면 그것을 씀)
# announce: (선택, 단기만) true → 다음 모니터 실행 때 '🔵 단기 | 새 주문안'을 바로 1회 보냄(조건 충족 알림과 별개)
# plan: (선택) 있으면 텔레그램에 주문(진입·SL·TP)과 사이즈(증거금/배수)를 같이 보냄
# 상위 항목(선택): s3_block = S3 신호를 보내지 않을 사유(예: "스윙 보유 중") · bedtime_note = 22시 취침 전 점검에 붙일 메모
#   (공개 저장소이므로 자본·달러 금액은 쓰지 않는다)
# trail: (선택) 보유 추세 포지션 {label, side, entry_time(ET), sl, mult} → 4H 마감마다 새 트레일링 SL 알림
# combo: 판단 전환 알림 — conds(모두 충족) [{m: close_4h/price/oi_agg_1h/oi_agg_4h/oi_agg_24h/cb_prem/cb_prem_raw/cme_ann/funding,
#        op: above/below, v: 숫자}] · close_4h가 있으면 새 4H 마감 때만 판단 · level은 기준 가격(표시용)
# expires: (선택, 모든 알림) "YYYY-MM-DD HH:MM"(ET) 이 시각이 지나면 알림 없이 자동 만료
# preview: (선택) true/false — 4H 확정 전 30분봉 예고 여부. 없으면 보유 정리·진입 검토(탐색 제외)·H3(섀도 제외)만 예고
# 보유 현황(30분): 진입 검토·단기·H3 알림(plan.entry 있음)이 울리면 매매 진행 중으로 보고 30분마다 현재가·수익률 알림
#   position: (선택) 알림 없이 들어간 포지션 수동 등록 {side, entry, sl, tp1, tp2, qty, leverage, label, id}
#   position_close: (선택) 추적 끝낼 id(쉼표 구분) 또는 "전체" — 수동 청산했을 때
"""


def q(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return f"{v:g}" if isinstance(v, float) else str(v)
    return json.dumps(str(v), ensure_ascii=False)


def validate_alerts(items):
    errs, ids = [], set()
    if not isinstance(items, list):
        return ["alerts는 목록이어야 함"]
    for i, a in enumerate(items, 1):
        tag = f"#{i} {a.get('id', '?')}"
        if not re.fullmatch(r"[A-Za-z0-9-]+", str(a.get("id", ""))):
            errs.append(f"{tag}: id는 영문·숫자·하이픈만")
        if a.get("id") in ids:
            errs.append(f"{tag}: id 중복")
        ids.add(a.get("id"))
        if a.get("type") not in TYPES:
            errs.append(f"{tag}: type 오류 {a.get('type')}")
        if not isinstance(a.get("level"), (int, float)) or isinstance(a.get("level"), bool):
            errs.append(f"{tag}: level은 숫자")
        if "once" in a and not isinstance(a["once"], bool):
            errs.append(f"{tag}: once는 true/false")
        if "preview" in a and not isinstance(a["preview"], bool):
            errs.append(f"{tag}: preview는 true/false")
        if "announce" in a and not isinstance(a["announce"], bool):
            errs.append(f"{tag}: announce는 true/false")
        if a.get("announce") and a.get("kind") != "단기":
            errs.append(f"{tag}: announce는 kind 단기에만")
        if "side" in a and a["side"] not in SIDES:
            errs.append(f"{tag}: side는 {'/'.join(SIDES)} 중 하나")
        if a.get("kind") and a["kind"] not in KINDS:
            errs.append(f"{tag}: kind는 {sorted(KINDS)} 중 하나")
        if "expires" in a and al.parse_et(a["expires"]) is None:
            errs.append(f"{tag}: expires는 'YYYY-MM-DD HH:MM'(ET)")
        if a.get("type") == "combo":
            cs = a.get("conds")
            if not isinstance(cs, list) or not cs:
                errs.append(f"{tag}: combo는 conds 목록 필요")
            else:
                for c in cs:
                    if not isinstance(c, dict) or c.get("m") not in al.COMBO_METRICS or c.get("op") not in ("above", "below") \
                            or not isinstance(c.get("v"), (int, float)) or isinstance(c.get("v"), bool):
                        errs.append(f"{tag}: conds 항목 오류 {c}")
        elif "conds" in a:
            errs.append(f"{tag}: conds는 combo에만")
        extra = set(a.get("plan") or {}) - PLAN_KEYS
        if extra:
            errs.append(f"{tag}: plan에 모르는 항목 {sorted(extra)}")
    return errs


META_KEYS = ("s3_block", "bedtime_note", "position_close")   # position_close: 보유 추적 끝낼 id(쉼표 구분, '전체' 가능)
POSITION_KEYS = {"id", "label", "side", "entry", "sl", "tp1", "tp2", "qty", "leverage"}   # 수동 보유 등록(30분 현황 알림)
TRAIL_KEYS = {"label", "side", "entry_time", "sl", "mult", "entry"}   # 보유 추세 포지션 트레일링 SL 알림(v14.0.0)


def validate_meta(meta):
    errs = []
    for k, v in (meta or {}).items():
        if k == "position":
            if v is None:
                continue
            if not isinstance(v, dict) or v.get("side") not in SIDES or not isinstance(v.get("entry"), (int, float)):
                errs.append("position은 {side: 롱/숏, entry: 숫자, sl, tp1, tp2, qty, leverage, label, id} 객체")
            elif set(v) - POSITION_KEYS:
                errs.append(f"position에 모르는 항목 {sorted(set(v) - POSITION_KEYS)}")
            continue
        if k == "trail":
            if v is None:
                continue
            if not isinstance(v, dict):
                errs.append("trail은 {label, side, entry_time, sl, mult, entry} 객체")
                continue
            if set(v) - TRAIL_KEYS:
                errs.append(f"trail에 모르는 항목 {sorted(set(v) - TRAIL_KEYS)}")
            if v.get("side") not in SIDES:
                errs.append("trail.side는 롱/숏")
            if not isinstance(v.get("sl"), (int, float)) or isinstance(v.get("sl"), bool):
                errs.append("trail.sl은 숫자")
            if "entry" in v and (not isinstance(v["entry"], (int, float)) or isinstance(v["entry"], bool)):
                errs.append("trail.entry는 숫자(진입가, H3 불타기 섀도 판정용)")
            try:
                parse_et(str(v.get("entry_time", "")))
            except Exception:  # noqa: BLE001
                errs.append("trail.entry_time은 'YYYY-MM-DD HH:MM'(ET)")
            continue
        if k not in META_KEYS:
            errs.append(f"모르는 상위 항목 {k} (허용: {', '.join(META_KEYS)})")
        elif v is not None and not isinstance(v, str):
            errs.append(f"{k}는 문자열")
    return errs


def dump_alerts(items, now_s=None, meta=None):
    import time
    now_s = int(now_s or time.time())
    L = [HEADER.rstrip("\n"),
         f"generated_ts: {now_s}            # 분석이 이 파일을 쓴 시각(모니터가 분석 누락 감지에 사용)",
         f"generated_et: {q(et(now_s))}"]
    for k in META_KEYS:
        if (meta or {}).get(k):
            L.append(f"{k}: {q(meta[k])}")
    if (meta or {}).get("trail"):
        L.append("trail:   # 보유 추세 포지션: 모니터가 4H 마감마다 새 트레일링 SL을 알림")
        for k in ("label", "side", "entry_time", "sl", "mult", "entry"):
            if k in meta["trail"]:
                L.append(f"  {k}: {q(meta['trail'][k])}")
    if (meta or {}).get("position"):
        L.append("position:   # 수동 보유 등록: 모니터가 30분마다 현재가·수익률 알림")
        for k in ("id", "label", "side", "entry", "sl", "tp1", "tp2", "qty", "leverage"):
            if k in meta["position"]:
                L.append(f"  {k}: {q(meta['position'][k])}")
    L.append("alerts:")
    for a in items:
        L.append(f"  - id: {q(a['id'])}")
        L.append(f"    type: {a['type']}")
        L.append(f"    level: {q(a['level'])}")
        for k in ("kind", "side", "situation", "action"):
            if a.get(k):
                L.append(f"    {k}: {q(a[k])}")
        if a.get("note"):
            L.append(f"    note: {q(a['note'])}")
        if a.get("conds"):
            L.append(f"    conds: {json.dumps(a['conds'], ensure_ascii=False)}")
        if a.get("expires"):
            L.append(f"    expires: {q(a['expires'])}")
        L.append(f"    once: {q(a.get('once', True))}")
        if "preview" in a:
            L.append(f"    preview: {q(a['preview'])}")
        if "announce" in a:
            L.append(f"    announce: {q(a['announce'])}")
        if a.get("plan"):
            L.append("    plan:")
            for k, v in a["plan"].items():
                L.append(f"      {k}: {q(v)}")
    return "\n".join(L) + "\n"


def carry_combo(items, existing, now_s):
    """새 목록에 판단 전환(combo) 알림이 하나도 없으면 기존 alerts.yaml의 만료 전 combo 알림을 그대로 유지한다.
    (간이 실행처럼 판단 전환을 만들지 않는 실행이 알림 파일을 다시 써도 감시가 끊기지 않게)"""
    if not isinstance(items, list) or any(isinstance(a, dict) and a.get("type") == "combo" for a in items):
        return items
    ids = {a.get("id") for a in items if isinstance(a, dict)}
    keep = []
    for a in (existing or {}).get("alerts") or []:
        if a.get("type") != "combo" or a.get("id") in ids:
            continue
        exp = al.parse_et(a["expires"]) if a.get("expires") else None
        if exp and exp <= now_s:
            continue
        keep.append(a)
    return items + keep


def run_alerts(path):
    import time
    data = load(path)
    items = data.get("alerts") if isinstance(data, dict) else data
    try:
        existing = yaml.safe_load((ROOT / "alerts.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        existing = {}
    items = carry_combo(items, existing, int(time.time()))
    meta = {k: v for k, v in data.items() if k != "alerts"} if isinstance(data, dict) else {}
    errs = validate_alerts(items) + validate_meta(meta)
    if errs:
        return False, errs
    text = dump_alerts(items, meta=meta)
    doc = yaml.safe_load(text) or {}
    back = doc.get("alerts")
    if not isinstance(doc.get("generated_ts"), int):
        return False, ["generated_ts 기록 실패"]
    if back is None or len(back) != len(items) or validate_alerts(back):
        return False, ["YAML 재검사 실패"]
    (ROOT / "alerts.yaml").write_text(text, encoding="utf-8")
    return True, [f"alerts.yaml 작성 완료 · 알림 {len(items)}개"]


# ---------------- verify ----------------

def run_verify(inp, summary):
    from . import structure as stc
    bars = load(ROOT / "output" / "bars_1h.json", []) or []
    rows = []
    for r in (inp["rows"] if isinstance(inp, dict) else inp):
        r = dict(r)
        for k in ("since", "entry_time"):
            if isinstance(r.get(k), str):
                r["since" if k == "since" else "entry_t"] = parse_et(r[k])
        r.pop("entry_time", None)
        rows.append(r)
    if not bars:
        return {"error": "output/bars_1h.json 없음(모니터 갱신 필요)"}
    out = stc.verify_rows(rows, bars, summary.get("atr4"))
    return {"bars_1h_from": et(bars[0]["t"]), "bars_1h_to": et(bars[-1]["t"]), "rows": out}


def fmt_verify(o):
    if "error" in o:
        return o["error"]
    L = [f"1H 봉 {o['bars_1h_from']} ~ {o['bars_1h_to']} ET"]
    for r in o["rows"]:
        head = f"#{r['id']} {r['side']} {r['entry']:,}: "
        if r["status"] == "진입가 미도달":
            L.append(head + f"진입가 미도달 · 최근접 {n0(r['closest'])} ({r['closest_atr']}×ATR)")
            continue
        ev = " → ".join(f"{k.upper()} {et(v)}" for k, v in r["events"].items()) or "SL·TP 미도달"
        L.append(head + f"진입 {et(r['entry_t'])} · Q {r['Q']} · R {r['R']} · {ev}")
    return "\n".join(L)


# ---------------- exits ----------------

def run_exits(inp):
    from . import exits as ex
    b1 = load(ROOT / "output" / "bars_1h.json", []) or []
    b4 = load(ROOT / "output" / "bars_4h.json", []) or []
    if not b1 or not b4:
        return {"error": "output/bars_1h.json·bars_4h.json 없음(모니터 갱신 필요)"}
    rows = []
    for r in (inp["rows"] if isinstance(inp, dict) else inp):
        r = dict(r)
        r["entry_t"] = parse_et(r.pop("entry_time")) if "entry_time" in r else int(r["entry_t"])
        rows.append(r)
    out = ex.compare(rows, b1, b4)
    return {"bars_1h_from": et(b1[0]["t"]), "bars_1h_to": et(b1[-1]["t"]), "rows": out}


def fmt_exits(o):
    if "error" in o:
        return o["error"]
    L = [f"1H 봉 {o['bars_1h_from']} ~ {o['bars_1h_to']} ET (E0 현행 · E2 BE 없음 · E3 3×ATR · E4 50/40/10)"]
    for r in o["rows"]:
        parts = []
        for m in ("E0", "E2", "E3", "E4"):
            x = r[m]
            parts.append(f"{m} {x['R']:+.2f}" + ("(진행 중)" if x["status"] == "진행 중" else "") if "R" in x else f"{m} {x['status']}")
        L.append(f"#{r['id']} {r['side']} {r['entry']:,}: " + " · ".join(parts))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="monitor.plan")
    ap.add_argument("cmd", choices=["plan", "h3", "alerts", "verify", "structure", "exits"])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--side")
    ap.add_argument("--entry-time")
    ap.add_argument("--prev-sl", type=float)
    a = ap.parse_args(argv)
    summary = load(ROOT / "output" / "summary.json", {}) or {}
    if a.cmd == "plan":
        out = run_plan(load(a.file), summary)
        print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else fmt_plan(out))
    elif a.cmd == "h3":
        bars = load(ROOT / "output" / "bars_4h.json", []) or []
        out = run_h3(a, bars)
        print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else fmt_h3(out, summary.get("price")))
    elif a.cmd == "verify":
        out = run_verify(load(a.file), summary)
        print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else fmt_verify(out))
    elif a.cmd == "exits":
        out = run_exits(load(a.file))
        print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else fmt_exits(out))
    elif a.cmd == "structure":
        from . import structure as stc
        st = summary.get("structure")
        print(json.dumps(st, ensure_ascii=False, indent=1) if a.json
              else "\n".join(stc.render(st, summary.get("price"), summary.get("atr4"))))
    else:
        ok, msgs = run_alerts(a.file)
        print("\n".join(msgs))
        if not ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
