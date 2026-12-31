"""15분마다 실행: 수집 → 계산 → 알림 → 요약 저장."""
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import alerts as al
from . import calc
from . import plan as pl
from . import fetch as fx
from . import indicators as ind
from . import news as nw
from . import preview as pv
from . import structure as stc
from . import s3 as s3m
from . import liquidity as lq
from . import etf_signal as es
from . import position as ps

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data", ROOT / "output"
ET = ZoneInfo("America/New_York")


def et(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%m/%d %H:%M")


def load_json(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def read_snapshots():
    p = DATA / "snapshots.csv"
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_snapshot(row):
    p = DATA / "snapshots.csv"
    new = not p.exists()
    with p.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def pct(a, b):
    return None if a in (None, "") or b in (None, "", 0) else (float(a) / float(b) - 1) * 100


def snap_ago(snaps, now_s, hours):
    target = now_s - hours * 3600
    best = None
    for s in snaps:
        t = int(s["ts"])
        if t <= target + 600:
            best = s
    return best


def h3_with_trend(sg, ma200):
    """신호 봉 종가가 일봉 MA200 순방향인지(롱: 위, 숏: 아래). MA200 없으면 False."""
    if not ma200:
        return False
    return sg["close"] > ma200 if sg["side"] == "롱" else sg["close"] < ma200


def trail_check(trail, b4, done4, state, price):
    """alerts.yaml trail(보유 추세 포지션)이 있으면 새 4H 마감마다 트레일링 SL 계산, 이익 쪽으로 움직였을 때만 알림."""
    if not trail or not done4:
        return None
    key = f"{trail['side']}|{trail['entry_time']}"
    st = state.get("trail") or {}
    if st.get("key") != key:
        st = {"key": key, "sl": float(trail["sl"]), "last_t": None}
    if st.get("last_t") == done4[-1]["t"]:
        return None
    st["last_t"] = done4[-1]["t"]
    s = calc.side_sign(trail["side"])
    known = max(float(trail["sl"]), st["sl"]) if s > 0 else min(float(trail["sl"]), st["sl"])
    r = calc.h3_trail(b4, pl.parse_et(trail["entry_time"]), trail["side"], prev_sl=known, mult=float(trail.get("mult", 3)))
    state["trail"] = st
    if r.get("extreme_close") is None or abs(r["sl"] - known) < 1:
        st["sl"] = known
        return None
    st["sl"] = r["sl"]
    return al.trail_alert(trail.get("label", "추세"), trail["side"], known, r["sl"], r["extreme_close"], price)


def h3_add_check(trail, sg, state, cfg):
    """v15.1.0 H3 불타기 섀도: trail(H3 보유)과 같은 방향 H3 신호면 '⚡ H3+' 알림 문구, 아니면 None.
    조건: 현재 SL(트레일링)이 진입가 이상(롱)/이하(숏) = 원 포지션 위험 0 · 포지션당 max_adds회."""
    ac = cfg.get("h3_add") or {}
    if not ac.get("enabled") or not trail or str(trail.get("label", "")).upper() != "H3" or trail.get("side") != sg["side"]:
        return None
    s = calc.side_sign(sg["side"])
    key = f"{trail['side']}|{trail['entry_time']}"
    st = state.get("trail") or {}
    cur = float(trail["sl"])
    if st.get("key") == key and st.get("sl") is not None:
        cur = max(cur, st["sl"]) if s > 0 else min(cur, st["sl"])
    entry = trail.get("entry")
    adds = state.setdefault("h3_add", {})
    if adds.get("key") != key:
        adds.clear(); adds.update({"key": key, "n": 0})
    mx = int(ac.get("max_adds", 2))
    reason = ""
    if entry is None:
        reason = "alerts.yaml trail에 진입가(entry) 없음"
    elif (cur - float(entry)) * s < 0:
        reason = "SL이 아직 진입가 전(본전 미도달)"
    elif sg.get("skip"):
        reason = "SL 거리 12% 초과"
    elif adds["n"] >= mx:
        reason = f"최대 {mx}회 도달"
    ok = not reason
    if ok:
        adds["n"] += 1
    return al.h3_add_alert(sg, cur, float(entry) if entry is not None else None, ok, adds["n"], mx, ac.get("mode", "섀도"), reason)


def run(now_s=None, fetcher=fx, send=al.telegram, news_fetch=None):
    now_s = now_s or int(time.time())
    DATA.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    alerts_doc = yaml.safe_load((ROOT / "alerts.yaml").read_text(encoding="utf-8")) or {}
    rules = alerts_doc.get("alerts", []) or []
    state = load_json(DATA / "state.json", {})
    errors = []

    # --- 수집 ---
    s, e = fetcher.window(now_s, cfg["hours_1h"])
    c1h = fetcher.candles(cfg["symbol"], 3600, s, e)
    s, e = fetcher.window(now_s, cfg["hours_15m"])
    try:
        c15 = fetcher.candles(cfg["symbol"], 900, s, e)
    except Exception as ex:  # noqa: BLE001
        c15, _ = [], errors.append(f"15분봉({ex})")
    try:
        s, e = fetcher.window(now_s, cfg["daily_days"] * 24)
        cd = fetcher.candles(cfg["symbol"], 86400, s, e)
    except Exception as ex:  # noqa: BLE001
        cd, _ = [], errors.append(f"일봉({ex})")
    try:
        tk = fetcher.ticker()
    except Exception as ex:  # noqa: BLE001
        tk, _ = None, errors.append(f"Deribit ticker({ex})")
    try:
        dv = fetcher.dvol(now_s)
    except Exception as ex:  # noqa: BLE001
        dv, _ = [], errors.append(f"DVOL({ex})")
    try:
        fg = fetcher.fear_greed()
    except Exception as ex:  # noqa: BLE001
        fg, _ = [], errors.append(f"공포탐욕({ex})")
    walls = load_json(DATA / "options.json", {})
    if now_s - walls.get("ts", 0) >= cfg["options_every_minutes"] * 60 - 120:
        try:
            price_now = (c15 or c1h)[-1]["c"]
            walls = {"ts": now_s, **ind.option_walls(fetcher.options(), price_now, now_s,
                                                     cfg["options_days"], cfg["options_range_pct"])}
            (DATA / "options.json").write_text(json.dumps(walls, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as ex:  # noqa: BLE001
            errors.append(f"옵션({ex})")
    flows = load_json(DATA / "flows.json", {})
    if hasattr(fetcher, "flows") and now_s - flows.get("ts", 0) >= cfg.get("flows_every_minutes", 60) * 60 - 120:
        try:
            new = fetcher.flows(now_s)
            from . import xmarket
            xmarket.mark_frozen(new.get("xmkt"), flows.get("xmkt"), now_s - flows.get("ts", 0))
            try:
                xmarket.track(new.get("xmkt"), DATA / "cme_basis.csv")   # 매시간 누적(24시간 전 비교용)
            except Exception as ex:  # noqa: BLE001
                errors.append(f"CME 기록({str(ex)[:60]})")
            for k in ("etf", "exch", "okx", "stable", "cot"):  # 실패한 항목은 직전 값 유지(기준 시각으로 구분)
                if k not in new and k in flows:
                    new[k] = flows[k]
            flows = new
            (DATA / "flows.json").write_text(json.dumps(flows, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as ex:  # noqa: BLE001
            flows = {**flows, "errors": [f"수급({ex})"]}
    liq_block = None
    if hasattr(fetcher, "liquidity"):   # 유동성(호가·청산·시장가 주도), 매 실행 · 실패해도 계속
        try:
            liq_block = fetcher.liquidity(now_s, DATA)
        except Exception as ex:  # noqa: BLE001
            liq_block = {"ts": now_s, "errors": [f"유동성({str(ex)[:60]})"]}

    # --- 계산 ---
    last = (c15[-1] if c15 and c15[-1]["t"] >= c1h[-1]["t"] else c1h[-1])
    price = last["c"]
    oi_block = None
    if hasattr(fetcher, "oi_agg"):   # 거래소 합산 OI(매 실행) · 실패해도 계속
        try:
            oi_block = fetcher.oi_agg(now_s, DATA, price, tk["oi_usd"] if tk else None)
        except Exception as ex:  # noqa: BLE001
            oi_block = {"ts": now_s, "errors": [f"합산 OI({str(ex)[:60]})"]}
    b4 = ind.resample(c1h, 4, now_s)
    done4 = [b for b in b4 if b["done"]]
    atr4 = ind.atr(b4, cfg["atr_period"])
    atr_pct = atr4 / price * 100 if atr4 else None
    above, below = ind.swing_levels(b4, atr4, price)
    h3_cur, h3_sig = calc.h3_state(b4, cfg.get("h3_lookback_bars", 120))
    h3 = {"current": h3_cur, "signals_recent": h3_sig[-3:]}
    # H3-S(v14.0.0 섀도): 4H 종가 > 직전 7일(42봉) 최고가, SL 1.5ATR — 롱·MA200 위 판정은 아래 daily 이후
    h3s_cur, h3s_sig = calc.h3_state(b4, cfg.get("h3s_lookback_bars", 42), sl_mult=1.5)
    b30 = ind.resample_minutes(c15, 30, now_s) if c15 else []
    last24 = [c for c in c1h if c["t"] >= now_s - 86400]
    hi24, lo24 = max(c["h"] for c in last24), min(c["l"] for c in last24)
    today0 = now_s - now_s % 86400
    closes_d = [c["c"] for c in cd if c["t"] < today0]  # 완성 일봉만 (UTC 기준)
    daily = {
        "ma20": ind.sma(closes_d, 20), "ma50": ind.sma(closes_d, 50), "ma200": ind.sma(closes_d, 200),
        "rsi": ind.rsi(closes_d) if len(closes_d) > 15 else None,
        "box_low": min(c["l"] for c in cd[-21:-1]) if len(cd) > 21 else None,
        "box_high": max(c["h"] for c in cd[-21:-1]) if len(cd) > 21 else None,
    }
    box_pos = None
    if daily["box_low"] and daily["box_high"]:
        rng = daily["box_high"] - daily["box_low"]
        r = (price - daily["box_low"]) / rng if rng else 0
        box_pos = "아래 이탈" if r < 0 else "위 이탈" if r > 1 else "하단 1/3" if r < 1 / 3 else "중앙 1/3" if r < 2 / 3 else "상단 1/3"

    try:
        short = short_block(c1h, now_s, price, cfg["atr_period"])
    except Exception as ex:  # noqa: BLE001
        short = {"ok": False, "error": f"단기 계산 오류({ex})"}
        errors.append(f"단기 계산({ex})")

    try:
        struct = stc.compute(done4, cd, atr4, price, now_s, above, below, daily, c1h)
    except Exception as ex:  # noqa: BLE001
        struct = {"ok": False, "error": f"구조 계산 오류({ex})"}
        errors.append(f"구조 계산({ex})")

    snaps = read_snapshots()
    funding = tk["funding_8h_pct"] if tk else None
    fb = ind.funding_bucket(funding, cfg["funding_pct"]) if funding is not None else None
    oi = tk["oi_usd"] if tk else None
    oi_rows = {}
    for h in (1, 4, 24):
        sp = snap_ago(snaps, now_s, h)
        if sp:
            oc, pc = pct(oi, sp["oi_usd"]), pct(price, sp["price"])
            oi_rows[f"{h}h"] = {"oi_chg": oc, "price_chg": pc, "type": ind.oi_type(pc, oc)}
    # 종합 방향 점수·4H 거래량 배수 (검증 전 참고·기록, monitor/liquidity.py)
    oi4_type = (oi_rows.get("4h") or {}).get("type")
    vol_x = lq.vol_multiple(done4)
    try:
        dirn = lq.direction(price, daily, done4, stc.swings, oi4_type,
                            (liq_block or {}).get("liq"), (liq_block or {}).get("taker"), (liq_block or {}).get("book"))
        if done4 and state.get("dir_last4") != done4[-1]["t"]:
            lq.log_row(DATA / "direction_log.csv", done4[-1]["t"] + 4 * 3600, done4[-1]["c"], dirn, vol_x, liq_block,
                       oi4_type, funding, ((flows or {}).get("okx") or {}).get("funding_8h_pct"))
            state["dir_last4"] = done4[-1]["t"]
    except Exception as ex:  # noqa: BLE001
        dirn = None
        errors.append(f"종합 방향({ex})")
    dvol_now = dv[-1]["c"] if dv else None
    dvol_chg = pct(dvol_now, dv[0]["c"]) if len(dv) > 1 else None
    basis = (tk["mark"] - price) if tk else None
    move4 = pct(price, next((c["o"] for c in c1h if c["t"] >= now_s - 4 * 3600), None))
    flags = []
    if atr_pct and atr_pct >= cfg["high_vol_pct"]:
        flags.append("고변동")
    if atr_pct and atr_pct > cfg["out_of_sample_pct"]:
        flags.append("표본 밖")
    if fb in ("≤p5", "≤p1"):
        flags.append("펀딩≤p5")
    if fb in ("≥p95", "≥p99"):
        flags.append("펀딩≥p95")
    if dvol_chg is not None and dvol_chg >= cfg["dvol_spike_pct"]:
        flags.append("DVOL 급등")
    if fg and fg[0]["value"] <= 15:
        flags.append("공탐≤15")
    if fg and fg[0]["value"] >= 80:
        flags.append("공탐≥80")

    # --- 알림 ---
    since = state.get("last_run", now_s - 900) - 60
    src = c15 or c1h
    recent = [c for c in src if c["t"] + (900 if c15 else 3600) > since] or src[-1:]
    ctx = {
        "price": price, "funding": funding, "funding_bucket": fb, "dvol": dvol_now, "dvol_chg_pct": dvol_chg,
        "move_4h_pct": move4, "errors": errors,
        "high_since_last": max((c["h"] for c in recent), default=price),
        "low_since_last": min((c["l"] for c in recent), default=price),
        "last_closed_4h": done4[-1] if done4 else None,
        "last4_et": et(done4[-1]["t"]) + " 시작" if done4 else "",
        "atr4": atr4, "alerts_generated_ts": alerts_doc.get("generated_ts"),
    }
    # 판단 전환(combo) 알림용: 합산 OI 변화(BTC 수량 기준)·코인베이스 프리미엄·CME 베이시스
    for h in ("1h", "4h", "24h"):
        ctx[f"oi_agg_{h}"] = (((oi_block or {}).get("chg") or {}).get(h) or {}).get("oi")
    xm = (flows or {}).get("xmkt") or {}
    ctx["cb_prem"] = (xm.get("premium") or {}).get("adj_pct")
    ctx["cb_prem_raw"] = (xm.get("premium") or {}).get("raw_pct")
    ctx["cme_ann"] = None if (xm.get("cme") or {}).get("stale") else (xm.get("cme") or {}).get("ann_pct")
    closed15 = [c["c"] for c in c15 if c["t"] + 900 <= now_s]
    ctx["rsi15"] = ind.rsi(closed15) if len(closed15) > 15 else None
    closed1h = [c["c"] for c in c1h if c["t"] + 3600 <= now_s]
    ctx["rsi1h"] = ind.rsi(closed1h) if len(closed1h) > 15 else None
    if atr4:
        near = sorted(above[:3] + below[:3], key=lambda l: abs(l["price"] - price))
        if near and abs(near[0]["price"] - price) <= cfg.get("rsi_alert_level_atr", 0.3) * atr4:
            ctx["near_level"] = {"price": near[0]["price"], "dist_atr": (near[0]["price"] - price) / atr4,
                                 "touches": near[0]["touches"]}
    # msgs 항목: (텍스트, 무음 여부, 현재가 줄 추가 여부)
    fired_msgs = al.evaluate(rules, ctx, state, now_s, cfg["alert_cooldown_hours"])
    fired_now = {rid for rid, t in (state.get("fired") or {}).items() if t == now_s}
    pv.note_confirmed(state, now_s, cfg, [m.split("\n")[0].split("| ", 1)[-1] for m in fired_msgs])
    msgs = [(m, False, True) for m in fired_msgs]
    try:   # 보유 포지션 30분 현황(진입가 도달 → 매매 진행 중)
        ps.start(rules, fired_now, state, ctx, now_s)
        msgs += [(m, sil, False) for m, sil in ps.run(state, ctx, now_s, cfg, alerts_doc)]
    except Exception as ex:  # noqa: BLE001
        errors.append(f"보유 현황({ex})")
    msgs += [(m, False, True) for m in al.short_announcements(rules, state, now_s)]
    s3_info = {}
    try:
        s3_msgs, s3_info = s3m.run(c1h, now_s, atr4, daily, ctx, state, cfg, alerts_doc)
        msgs += [(m, False, True) for m in s3_msgs]
    except Exception as ex:  # noqa: BLE001
        errors.append(f"S3({ex})")
    try:
        bt = s3m.bedtime(now_s, state, cfg, rules, alerts_doc, price)
        if bt:
            msgs.append((bt, False, False))
    except Exception as ex:  # noqa: BLE001
        errors.append(f"취침 점검({ex})")
    try:
        msgs += [(m, sil, True) for m, sil in pv.run(rules, b30, done4, atr4, state, now_s, cfg, fired_now)]
    except Exception as ex:  # noqa: BLE001
        errors.append(f"예고({ex})")
    msgs += [(m, False, True) for m in al.system_alerts(ctx, state, now_s, cfg)]
    ma200 = daily.get("ma200")
    if cfg.get("h3_auto_alert") and h3_sig and done4 and h3_sig[-1]["t"] == done4[-1]["t"] \
            and state.get("h3_last_sig") != h3_sig[-1]["t"]:
        state["h3_last_sig"] = h3_sig[-1]["t"]
        sg = h3_sig[-1]
        if h3_with_trend(sg, ma200):   # MA200 역방향 신호는 알리지 않음(v14.0.0, 역방향 섀도 중단)
            add = None
            try:   # v15.1.0: H3 보유 중 같은 방향 재신호 → '⚡ H3+' 불타기 섀도 알림으로 대체
                add = h3_add_check(alerts_doc.get("trail"), sg, state, cfg)
            except Exception as ex:  # noqa: BLE001
                errors.append(f"H3 불타기({ex})")
            msgs.append((add or al.h3_signal_alert(sg, night=al.in_quiet_hours(sg["t"] + 14400, cfg.get("quiet_hours_et"))), False, True))
    h3s_long = [x for x in h3s_sig if x["side"] == "롱" and h3_with_trend(x, ma200)]
    # H3-S숏(v14.1.0 실전 0.5%): 7일 저가 이탈 + 일봉 MA50 < MA200 + MA200이 20일 전보다 하락
    ma200_20 = ind.sma(closes_d[:-20], 200) if len(closes_d) > 220 else None
    bear = bool(ma200 and daily.get("ma50") and ma200_20 and daily["ma50"] < ma200 and ma200 < ma200_20)
    h3s_short = [x for x in h3s_sig if x["side"] == "숏" and bear and h3_with_trend(x, ma200)]
    h3["h3s"] = {"current": h3s_cur, "signals_recent": h3s_long[-3:], "short_recent": h3s_short[-3:], "ma200": ma200, "bear": bear}
    if done4 and not (h3_sig and h3_sig[-1]["t"] == done4[-1]["t"]):   # 같은 봉 H3 신호가 있으면 H3 우선
        for lab, lst, key in (("H3-S", h3s_long, "h3s_last_sig"), ("H3-S숏", h3s_short, "h3ss_last_sig")):
            if cfg.get("h3s_auto_alert") and lst and lst[-1]["t"] == done4[-1]["t"] and state.get(key) != lst[-1]["t"]:
                state[key] = lst[-1]["t"]
                night = al.in_quiet_hours(lst[-1]["t"] + 14400, cfg.get("quiet_hours_et"))
                msgs.append((al.h3_signal_alert(lst[-1], night=night, label=lab, days=7), False, True))
    etf_info = {}
    try:   # S4 ETF 순유입 모멘텀(v15.0.0 실전 1%)
        em, etf_info = es.run(flows, state, now_s, price, atr4, cfg.get("etf_signal"))
        msgs += [(m, False, True) for m in em]
    except Exception as ex:  # noqa: BLE001
        errors.append(f"ETF 신호({ex})")
    try:
        tm = trail_check(alerts_doc.get("trail"), b4, done4, state, price)
        if tm:
            msgs.append((tm, False, True))
    except Exception as ex:  # noqa: BLE001
        errors.append(f"트레일링({ex})")
    # 뉴스 속보 (실제 실행에서만. 테스트의 가짜 fetcher는 news_fetch를 넘길 때만)
    news_cfg, news_errors = cfg.get("news") or {}, []
    if news_cfg.get("enabled") and (news_fetch or fetcher is fx):
        open1h = next((c["o"] for c in c1h if c["t"] >= now_s - 3600), None)
        try:
            nm, news_errors = nw.run(state, now_s, news_cfg, price, pct(price, open1h),
                                     al.in_quiet_hours(now_s, cfg.get("quiet_hours_et")), news_fetch or nw.fetch_all)
            msgs += [(m, False, False) for m in nm]  # 뉴스는 기존 형식(현재가 줄 포함) 유지
        except Exception as ex:  # noqa: BLE001
            news_errors = [f"뉴스({ex})"]
    if done4:
        state["last_4h_t_seen"] = done4[-1]["t"]
    state["last_run"] = now_s
    log = state.setdefault("alert_log", [])
    ns = pv.night_summary(state, now_s, cfg, c1h, price, rules)
    if ns:
        msgs.append((ns, False, False))
    final = []
    for m, silent, add_price in msgs:
        if add_price:
            head, _, rest = m.partition("\n")
            m = f"{head}\n현재: {price:,.0f}" + (f"\n{rest}" if rest else "")
        text = m + f"\n({et(now_s)} ET)"
        send(text, silent=True) if silent and send is al.telegram else send(text)
        log.append({"t": now_s, "msg": ps.log_title(m), **({"silent": True} if silent else {})})
        final.append(m)
    state["alert_log"] = log[-20:]

    # --- 저장 ---
    append_snapshot({
        "ts": now_s, "et": et(now_s), "price": round(price, 1), "mark": tk["mark"] if tk else "",
        "funding_8h_pct": round(funding, 5) if funding is not None else "", "oi_usd": oi or "",
        "dvol": dvol_now or "", "fng": fg[0]["value"] if fg else "", "atr4": round(atr4) if atr4 else "",
    })
    (OUT / "bars_4h.json").write_text(json.dumps(
        [{k: (round(b[k], 1) if k in "ohlcv" else b[k]) for k in ("t", "o", "h", "l", "c", "v")} for b in done4]),
        encoding="utf-8")
    (OUT / "bars_1h.json").write_text(json.dumps(
        [{k: (round(c[k], 1) if k in "ohlcv" else c[k]) for k in ("t", "o", "h", "l", "c", "v")}
         for c in c1h if c["t"] + 3600 <= now_s]),  # 마감된 1H 봉만 → 1시간에 한 번만 바뀜(저장소 용량)
        encoding="utf-8")
    (DATA / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {
        "generated_utc": datetime.fromtimestamp(now_s, timezone.utc).isoformat(), "generated_et": et(now_s),
        "price": price, "price_time_et": et(last["t"]), "range_24h": [lo24, hi24],
        "range_24h_pct": (hi24 - lo24) / price * 100, "move_4h_pct": move4,
        "atr4": atr4, "atr4_pct": atr_pct, "daily": daily, "box_pos": box_pos,
        "levels_above": above, "levels_below": below,
        "funding_8h_pct": funding, "funding_bucket": fb, "oi_usd": oi, "oi_change": oi_rows,
        "basis_usd": basis, "dvol": dvol_now, "dvol_chg_24h_pct": dvol_chg, "fear_greed": fg[:1],
        "options": walls, "flows": flows, "oi_agg": oi_block, "liquidity": liq_block, "direction": dirn, "vol_x": vol_x, "etf_signal": etf_info, "h3": h3, "structure": struct, "short": short, "s3": s3_info, "flags": flags, "errors": errors, "alert_log": state["alert_log"][-8:],
        "news_recent": (state.get("news") or {}).get("sent", [])[-8:], "news_errors": news_errors,
        "active_alerts": [r for r in rules if r.get("id") not in state.get("done", [])],
        "positions": list((state.get("positions") or {}).values()),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (OUT / "summary.md").write_text(render_md(summary, b4, c1h, b30), encoding="utf-8")
    print(f"ok {et(now_s)} price {price:,.0f} alerts {len(final)} errors {len(errors)}")
    return summary, final


def ema(vals, n):
    if len(vals) < n:
        return None
    k, e = 2 / (n + 1), sum(vals[:n]) / n
    for v in vals[n:]:
        e = v * k + (1 - k) * e
    return e


def short_block(c1h, now_s, price, period=14):
    """단기(S1) 참고값: 마감된 1H 봉 기준 ATR·EMA20·RSI, 최근 48시간 1H 프랙탈 고·저점(현재가 위·아래 3개)."""
    done = [c for c in c1h if c["t"] + 3600 <= now_s]
    if len(done) < 50:
        return {"ok": False, "error": "1H 봉 부족"}
    closes = [c["c"] for c in done]
    a1 = ind.atr(done, period)
    recent = done[-48:]
    sw = stc.swings(recent, k=2)
    hs = sorted({round(x[2]) for x in sw if x[1] == "H" and x[2] > price})[:3]
    ls = sorted({round(x[2]) for x in sw if x[1] == "L" and x[2] < price}, reverse=True)[:3]
    return {"ok": True, "atr1h": a1, "atr1h_pct": a1 / price * 100 if a1 else None,
            "ema20_1h": ema(closes, 20), "rsi1h": ind.rsi(closes),
            "hi24": max(c["h"] for c in done[-24:]), "lo24": min(c["l"] for c in done[-24:]),
            "swing_above": hs, "swing_below": ls, "last_close_t": done[-1]["t"]}


def render_short(sh, price):
    if not sh or not sh.get("ok"):
        return ["## 단기 (1H, S1 참고값)", f"- 계산 불가: {(sh or {}).get('error', '-')}"]
    L = ["## 단기 (1H, S1 참고값 · 마감 봉 기준)"]
    e = sh["ema20_1h"]
    L.append(f"- 1H ATR {f0(sh['atr1h'])} ({sh['atr1h_pct']:.2f}%) · EMA20 {f0(e)}"
             + (f" (현재가 {'위' if price >= e else '아래'} {abs(price - e) / sh['atr1h']:.1f}×ATR)" if e and sh["atr1h"] else "")
             + (f" · RSI {sh['rsi1h']:.1f}" if sh.get("rsi1h") is not None else ""))
    L.append(f"- 1H 스윙(48h) 위: {' / '.join(f'{x:,}' for x in sh['swing_above']) or '없음'}"
             f" · 아래: {' / '.join(f'{x:,}' for x in sh['swing_below']) or '없음'}"
             f" · 24h {f0(sh['lo24'])}~{f0(sh['hi24'])}")
    return L


def f0(x):
    return "-" if x is None else f"{x:,.0f}"


def f2(x, s=""):
    return "-" if x is None else f"{x:+.2f}{s}"


def render_flows(fl):
    if not fl:
        return []
    L = []
    e = fl.get("etf")
    if e:
        lst = e["last"]
        ib = f" (IBIT {lst['ibit']:+,.1f})" if lst.get("ibit") is not None else (" (⚠ 잠정: IBIT 미집계)" if es.provisional(e) else "")
        st = e.get("streak") or 0
        L.append(f"- ETF 순유입(Farside, $M): {lst['date'][5:].replace('-', '/')} {lst['total']:+,.1f}{ib} · "
                 + " · ".join(f"{n}일 합 {e[k]:+,.1f}" for n, k in ((3, "sum3"), (5, "sum5"), (7, "sum7")) if e.get(k) is not None) + " · "
                 + (f"연속 {'유입' if st > 0 else '유출'} {abs(st)}일" if st else "보합"))
    x = fl.get("exch")
    if x:
        L.append(f"- 거래소 순유입(Coin Metrics, BTC, +=거래소로 유입): {x['date'][5:].replace('-', '/')} {x['net_btc']:+,} (30일 z {x['z30']:+.1f}) · 7일 합 {x['net7_btc']:+,} · 유입량 30일 평균의 {x['inflow_x30']}배"
                 + (f" · ⚠ 30일 안 ±10만 BTC 이상치 {x['outliers']}일(합·z·배수 신뢰 낮음)" if x.get("outliers") else ""))
    o = fl.get("okx")
    if o:
        ls7 = f" (7일 전 {o['ls_ratio_7d_ago']:.2f})" if o.get("ls_ratio_7d_ago") else ""
        L.append(f"- OKX 펀딩 {o['funding_8h_pct']:+.4f}%/8h · 롱/숏 계정비 {o['ls_ratio']:.2f}{ls7}")
        top = []
        for k, name in (("top_pos", "포지션"), ("top_acct", "계정")):
            if o.get(k) is not None:
                ago = f" (7일 전 {o[k + '_7d_ago']:.2f})" if o.get(k + "_7d_ago") else ""
                top.append(f"{name} {o[k]:.2f}{ago}")
        if top:
            L[-1] += " · 상위 트레이더(고래) 롱/숏 " + " / ".join(top)
    if L:
        L[-1] += f" · 수급 기준 {et(fl['ts'])}"
    if fl.get("lsr"):    # 거래소별 롱 비율 (monitor/positioning.py)
        from . import positioning
        L.extend(positioning.render(fl["lsr"], o))
    from . import capital    # 스테이블코인 공급·CME 기관 포지션
    L.extend(capital.render(fl))
    if fl.get("xmkt"):   # CME 베이시스·코인베이스 프리미엄·매크로 (monitor/xmarket.py, 같은 1시간 주기)
        from . import xmarket
        L.extend(xmarket.render(fl["xmkt"]))
    if fl.get("errors"):
        L.append("- 수급 조회 실패: " + ", ".join(fl["errors"]))
    return L


def render_md(s, b4, c1h, b30):
    d = s["daily"]
    L = [f"# BTC 모니터 요약 ({s['generated_et']} ET)", ""]
    L.append(f"- 현재가 {f0(s['price'])} (Coinbase, {s['price_time_et']} ET) · 24h {f0(s['range_24h'][0])}~{f0(s['range_24h'][1])} ({s['range_24h_pct']:.1f}%) · 4h {f2(s['move_4h_pct'], '%')}")
    L.append(f"- 4H ATR {f0(s['atr4'])} ({s['atr4_pct']:.2f}%) · 플래그: {', '.join(s['flags']) or '없음'}" if s["atr4"] else "- 4H ATR 계산 불가")
    L.append(f"- 일봉 MA20 {f0(d['ma20'])} / MA50 {f0(d['ma50'])} / MA200 {f0(d['ma200'])} · RSI {d['rsi']:.1f}" if d["rsi"] else "- 일봉 데이터 부족")
    L.append(f"- 박스(20일) {f0(d['box_low'])}~{f0(d['box_high'])} · 위치 {s['box_pos']}")
    fund = '-' if s['funding_8h_pct'] is None else f"{s['funding_8h_pct']:+.4f}"
    L.append(f"- 펀딩 {fund}%/8h ({s['funding_bucket']}) · OI ${(s['oi_usd'] or 0)/1e9:.2f}B · 베이시스 {f2(s['basis_usd'])}")
    for k, v in s["oi_change"].items():
        L.append(f"  - OI {k}: {f2(v['oi_chg'], '%')} / 가격 {f2(v['price_chg'], '%')} → {v['type']}")
    L.append(f"- DVOL {f0(s['dvol'])} (24h {f2(s['dvol_chg_24h_pct'], '%')}) · 공포탐욕 {s['fear_greed'][0]['value'] if s['fear_greed'] else '-'}")
    o = s["options"] or {}
    if o.get("puts"):
        L.append("- 옵션 벽 풋: " + ", ".join(f"{p['strike']:,}({p['oi']:,}, {p['main_expiry']})" for p in o["puts"])
                 + " / 콜: " + ", ".join(f"{c['strike']:,}({c['oi']:,}, {c['main_expiry']})" for c in o["calls"])
                 + f" · 최대 만기 {o.get('biggest_expiry')} ({f0(o.get('biggest_expiry_oi'))} BTC) · 기준 {et(o['ts'])}")
    from . import oi_agg as oa
    L.extend(oa.render(s.get("oi_agg")))
    L.extend(render_flows(s.get("flows") or {}))
    L.extend(es.render(s.get("etf_signal")))
    L.extend(lq.render(s.get("liquidity"), s.get("direction"), s.get("vol_x")))
    if s.get("h3") and s["h3"].get("current"):
        L.extend("- " + x if not x.startswith("- ") else "  " + x for x in pl.fmt_h3(s["h3"], s["price"]).split("\n"))
        hs = s["h3"].get("h3s") or {}
        if hs.get("current"):
            c, a = hs["current"], hs["current"]["atr"]
            pos = "위" if hs.get("ma200") and s["price"] > hs["ma200"] else "아래"
            sig = " / ".join(f"{et(x['t'] + 14400)} 마감 종가 {f0(x['close'])} · SL {f0(x['sl'])}" for x in hs["signals_recent"]) or "없음"
            sig2 = " / ".join(f"{et(x['t'] + 14400)} 마감 종가 {f0(x['close'])} · SL {f0(x['sl'])}" for x in hs.get("short_recent", [])) or "없음"
            L.append(f"- H3-S 7일 최고 {f0(c['hi20'])} ({(c['hi20'] - s['price']) / a:+.1f}×ATR) / 최저 {f0(c['lo20'])} ({(c['lo20'] - s['price']) / a:+.1f}×ATR) · 일봉 MA200 {pos}"
                     + f" · 하락장 조건 {'충족' if hs.get('bear') else '미충족'} · 최근 롱 신호: {sig} · 최근 숏 신호: {sig2}")
    L.append("")
    L.append("## 레벨 (4H 프랙탈, 0.3×ATR 묶음: 가격[범위] 터치·종류)")
    L.append("- 위: " + " / ".join(f"{l['price']:,}[{l['low']:,}~{l['high']:,}] {l['touches']}회{l['kinds']}{'·라운드' if l['round'] else ''}" for l in s["levels_above"]))
    L.append("- 아래: " + " / ".join(f"{l['price']:,}[{l['low']:,}~{l['high']:,}] {l['touches']}회{l['kinds']}{'·라운드' if l['round'] else ''}" for l in s["levels_below"]))
    L.append("")
    L.extend(stc.render(s.get("structure"), s["price"], s["atr4"]))
    L.append("")
    L.extend(render_short(s.get("short"), s["price"]))
    L.append("")
    L.append("## 4H 봉 (ET 시작, O/H/L/C/거래량, *=진행 중)")
    for b in b4[-30:]:
        L.append(f"{et(b['t'])}{'' if b['done'] else '*'} {b['o']:.0f}/{b['h']:.0f}/{b['l']:.0f}/{b['c']:.0f}/{b['v']:.0f}")
    L.append("")
    L.append("## 1H 봉 최근 12개")
    for c in c1h[-12:]:
        L.append(f"{et(c['t'])} {c['o']:.0f}/{c['h']:.0f}/{c['l']:.0f}/{c['c']:.0f}/{c['v']:.0f}")
    if b30:
        L.append("")
        L.append("## 30분 봉 최근 8개")
        for b in b30[-8:]:
            L.append(f"{et(b['t'])}{'' if b['done'] else '*'} {b['o']:.0f}/{b['h']:.0f}/{b['l']:.0f}/{b['c']:.0f}")
    L.append("")
    L.append("## 알림")
    p3 = (s.get("s3") or {}).get("pending")
    L.append("- S3 대기 지정가: " + (f"{p3['side']} {p3['level']:,.0f} · SL {p3['sl']:,.0f} · TP {p3['tp']:,.0f} · 유효 ~{et(p3['exp'])}" if p3 else "없음")
             + " · 최근 S3: " + (" / ".join(f"{et(x['t'])} {x['side']} {x['level']:,.0f} {x.get('result', '발송')}" for x in (s.get("s3") or {}).get("recent", [])[-4:]) or "없음"))
    L.extend(ps.render({"positions": {p["id"]: p for p in s.get("positions") or []}}, s["price"]))
    L.append("- 대기 중: " + (" / ".join(f"{a['id']}({a['type']} {a['level']:,})" for a in s["active_alerts"]) or "없음"))
    L.append("- 최근 발송: " + (" / ".join(f"{et(a['t'])} {a['msg']}" for a in s["alert_log"]) or "없음"))
    if s.get("news_recent"):
        L.append("- 최근 뉴스 속보: " + " / ".join(f"{et(n['t'])} [{n.get('src', '')}] {n['title'][:80]}" for n in s["news_recent"][-5:]))
    if s["errors"]:
        L.append("- 조회 실패: " + ", ".join(s["errors"]))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    run()
