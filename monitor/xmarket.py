"""시장 간 수급 참고값 (1시간마다, flows.collect에서 호출): CME 베이시스 · 코인베이스 프리미엄 · 매크로.

- CME 베이시스: Yahoo 계약별 시세(BTC{월코드}{연}.CME, 만기까지 14일 이상 남은 가장 가까운 월물)
  vs Coinbase 현물 → 기간 % · 연율 %(×365/남은 일수) · 24시간 전 연율.
  매시간 값을 data/cme_basis.csv에 계속 쌓고(휴장·정지 제외, 삭제하지 않음) 24시간 전 비교는 이 기록을 먼저 쓴다. 만기 = 계약월 마지막 금요일
  (12/25·1/1이면 하루 앞당김, 근사). CME 휴장(주말·매일 17~18시 ET) 중에는 가격이 멈춰 있으므로 '정지' 표시.
- 코인베이스 프리미엄: Coinbase BTC-USD vs 바이낸스 BTC-USDT(data-api.binance.vision, 실패 시 OKX) 1H 종가.
  USDT 가격(Coinbase USDT-USD)으로 달러 환산한 '보정값'을 주로 쓰고, 업계 관행값(보정 전)도 함께 둔다.
- 매크로: 달러 인덱스(DX-Y.NYB) · 미국 10년물 금리(^TNX, %) · 나스닥100 선물(NQ=F), 값과 24시간 변화.
모두 공개 API(키 불필요, 2026-12-16 GitHub Actions 접근 확인). 참고 표시용이며 매매 신호에 쓰지 않는다.
"""
import csv
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

UA = {"User-Agent": "Mozilla/5.0 (btc-swing-monitor)"}
YH = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
CB = "https://api.exchange.coinbase.com"
MONTH_CODE = "FGHJKMNQUVXZ"
MIN_DAYS = 14
ET = ZoneInfo("America/New_York")


def _get(url, params=None, tries=2):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=20)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]}: {last}")


# ---------- 계산 (외부 호출 없음) ----------
def cme_expiry(year, month):
    """계약월 마지막 금요일(12/25·1/1이면 전 영업일). 반환: date."""
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    while d.weekday() != 4:
        d -= timedelta(days=1)
    while (d.month, d.day) in ((12, 25), (1, 1)) or d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def pick_contract(today, min_days=MIN_DAYS):
    """만기까지 min_days 이상 남은 가장 가까운 월물. 반환: (Yahoo 심볼, 만기 date, 남은 일수)."""
    y, m = today.year, today.month
    for _ in range(3):
        exp = cme_expiry(y, m)
        days = (exp - today).days
        if days >= min_days:
            return f"BTC{MONTH_CODE[m - 1]}{y % 100:02d}.CME", exp, days
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    raise ValueError("월물 선택 실패")


def at_or_before(bars, t):
    """t 이하 마지막 봉의 종가(없으면 None). bars: [{t, c}] 오래된 순."""
    best = None
    for b in bars:
        if b["t"] <= t:
            best = b["c"]
        else:
            break
    return best


def basis(fut, spot, days):
    if not (fut and spot and days and days > 0):
        return None, None
    p = (fut / spot - 1) * 100
    return p, p * 365 / days


def change(bars, hours=24):
    """마지막 봉과 hours 전 봉 비교. 반환: (현재, 이전) 또는 (현재, None)."""
    if not bars:
        return None, None
    last = bars[-1]
    return last["c"], at_or_before(bars, last["t"] - hours * 3600)


# ---------- 수집 ----------
def _parse_yahoo(j):
    """Yahoo chart 응답 → (봉, 현재가, 체결 시각). 봉이 비면 quote가 [{}]로 와서 'close' 키가 없다(2026-12-31 CME 상품)."""
    res = ((j.get("chart") or {}).get("result") or [{}])[0] or {}
    q = (((res.get("indicators") or {}).get("quote") or [{}])[0] or {}).get("close") or []
    bars = [{"t": int(t), "c": c} for t, c in zip(res.get("timestamp") or [], q) if c is not None]
    m = res.get("meta") or {}
    return bars, m.get("regularMarketPrice"), m.get("regularMarketTime")


def yahoo_bars(sym, rng="5d"):
    """1H 봉. 비어 있으면 30분봉(매시 후반 봉 = 1H 종가)으로 한 번 더 받고, 그래도 없으면 현재가만 돌려준다."""
    bars, px, t = _parse_yahoo(_get(YH.format(sym), {"interval": "1h", "range": rng}))
    if not bars:
        try:
            b30, px2, t2 = _parse_yahoo(_get(YH.format(sym), {"interval": "30m", "range": rng}))
            bars = [{"t": b["t"] - 1800, "c": b["c"]} for b in b30 if b["t"] % 3600 == 1800]
            px, t = (px2, t2) if px2 else (px, t)
        except Exception:  # noqa: BLE001
            pass
    if not bars and not px:
        raise ValueError(f"야후 {sym} 시세 없음")
    return bars, px, t


def cb_bars(product, hours=30):
    rows = _get(f"{CB}/products/{product}/candles", {"granularity": 3600})
    out = [{"t": int(r[0]), "c": float(r[4])} for r in rows]
    out.sort(key=lambda x: x["t"])
    return out[-hours:]


def spot_at(t):
    """t 시점의 Coinbase 현물(5분봉). 선물 체결 시각과 맞추는 용도, 없으면 None."""
    rows = _get(f"{CB}/products/BTC-USD/candles", {"granularity": 300})
    return at_or_before(sorted(({"t": int(r[0]), "c": float(r[4])} for r in rows), key=lambda b: b["t"]), t)


def usdt_bars_binance():
    rows = _get("https://data-api.binance.vision/api/v3/klines", {"symbol": "BTCUSDT", "interval": "1h", "limit": 30})
    return [{"t": int(r[0]) // 1000, "c": float(r[4])} for r in rows], "바이낸스"


def usdt_bars_okx():
    rows = _get("https://www.okx.com/api/v5/market/candles", {"instId": "BTC-USDT", "bar": "1H", "limit": "30"})["data"]
    out = [{"t": int(r[0]) // 1000, "c": float(r[4])} for r in rows]
    out.sort(key=lambda x: x["t"])
    return out, "OKX"


def cme(now_s, spot_bars):
    today = datetime.fromtimestamp(now_s, timezone.utc).date()
    sym, exp, days = pick_contract(today)
    fb, fpx, ftime = yahoo_bars(sym)
    if not fpx:
        raise ValueError(f"야후 {sym} 현재가 없음")
    spot = spot_bars[-1]["c"] if spot_bars else None
    # Yahoo 선물 가격은 10분 이상 늦다 → 급변 때 베이시스가 부풀지 않게 같은 시각 현물과 비교
    if ftime:
        try:
            spot = spot_at(ftime) or spot
        except Exception:  # noqa: BLE001
            pass
    p, ann = basis(fpx, spot, days)
    # 24시간 전: 같은 시각 선물·현물 1H 종가
    t0 = (ftime or now_s) - 24 * 3600
    p0, ann0 = basis(at_or_before(fb, t0), at_or_before(spot_bars, t0), days + 1)
    return {"symbol": sym.replace(".CME", ""), "expiry": exp.isoformat(), "days": days, "fut": fpx, "spot": spot,
            "basis_pct": p, "ann_pct": ann, "ann_24h_ago": ann0,
            "stale": not ftime or now_s - ftime > 2 * 3600, "fut_time": ftime}


def mark_frozen(cur, prev, gap_s, min_gap_s=2400):
    """조기 폐장·휴일에 Yahoo가 시각만 갱신하는 경우: 40분 이상 지난 직전 조회와 선물 가격이 똑같으면 정지로 본다.
    cur·prev = collect() 결과, gap_s = 두 조회 간격(초). 한 번 정지면 선물 가격이 바뀔 때까지 유지한다."""
    c, p = (cur or {}).get("cme"), (prev or {}).get("cme")
    if not (c and p and c.get("fut") and c["fut"] == p.get("fut") and c.get("symbol") == p.get("symbol")):
        return
    if p.get("stale") or gap_s >= min_gap_s:
        c["stale"] = True


HIST_COLS = ["fut_time", "time_et", "symbol", "days", "fut", "spot", "basis_pct", "ann_pct"]


def read_hist(path):
    """data/cme_basis.csv → [{fut_time, symbol, ann_pct, ...}]. 없거나 깨진 행은 건너뛴다."""
    out = []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    out.append({**r, "fut_time": int(r["fut_time"]), "ann_pct": float(r["ann_pct"])})
                except (KeyError, TypeError, ValueError):
                    continue
    except OSError:
        pass
    return out


def hist_ago(hist, symbol, t, hours=24, tol_s=5400):
    """같은 월물에서 t − hours에 가장 가까운(±90분) 저장 연율. 없으면 None."""
    target = t - hours * 3600
    c = [h for h in hist if h.get("symbol") == symbol and abs(h["fut_time"] - target) <= tol_s]
    return min(c, key=lambda h: abs(h["fut_time"] - target))["ann_pct"] if c else None


def track(x, path):
    """CME 값을 기록에 한 줄 추가하고 24시간 전 연율을 기록으로 채운다. 조회 실패면 마지막 저장값을 cme_last로 붙인다.
    mark_frozen 뒤에 부른다(정지·휴장 값은 저장하지 않음)."""
    if x is None:
        return
    hist, c = read_hist(path), x.get("cme")
    if not c:
        if hist:
            x["cme_last"] = {k: hist[-1][k] for k in ("fut_time", "symbol", "ann_pct")}
        return
    t = c.get("fut_time")
    if not t or c.get("ann_pct") is None:
        return
    ago = hist_ago(hist, c["symbol"], t)
    if ago is not None:
        c["ann_24h_ago"] = ago
    if c.get("stale") or any(h["fut_time"] >= t for h in hist[-1:]):
        return
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        if new:
            w.writerow(HIST_COLS)
        w.writerow([t, datetime.fromtimestamp(t, ET).strftime("%Y-%m-%d %H:%M"), c["symbol"], c["days"], c["fut"],
                    round(c["spot"], 2), round(c["basis_pct"], 4), round(c["ann_pct"], 3)])


def premium(spot_bars):
    try:
        ub, src = usdt_bars_binance()
    except Exception:  # noqa: BLE001
        ub, src = usdt_bars_okx()
    usdt = cb_bars("USDT-USD")
    by_t = {b["t"]: b["c"] for b in ub}
    ut = {b["t"]: b["c"] for b in usdt}
    raw, adj = [], []
    for b in spot_bars:
        if b["t"] in by_t:
            raw.append((b["c"] / by_t[b["t"]] - 1) * 100)
            if b["t"] in ut:
                adj.append((b["c"] / (by_t[b["t"]] * ut[b["t"]]) - 1) * 100)
    if not raw:
        raise ValueError("시각 맞춤 실패")
    last24 = adj[-24:] if adj else []
    return {"src": src, "raw_pct": raw[-1], "adj_pct": adj[-1] if adj else None,
            "adj_24h_avg": sum(last24) / len(last24) if last24 else None,
            "usdt_usd": usdt[-1]["c"] if usdt else None}


def macro(now_s):
    out = {}
    for key, sym in (("dxy", "DX-Y.NYB"), ("us10y", "^TNX"), ("nq", "NQ=F")):
        try:
            bars, px, t = yahoo_bars(sym)
            if not bars and (not t or now_s - t > 2 * 3600):    # 봉 없이 오래된 현재가만 있으면 쓰지 않는다
                raise ValueError("오래된 값")
            cur, prev = change(bars)
            out[key] = {"v": px or cur, "prev": prev}
        except Exception:  # noqa: BLE001
            out[key] = None
    return out


def collect(now_s):
    out, errors = {}, []
    try:
        spot_bars = cb_bars("BTC-USD")
    except Exception as e:  # noqa: BLE001
        spot_bars = []
        errors.append(f"현물({str(e)[:60]})")
    for key, fn in (("cme", lambda: cme(now_s, spot_bars)), ("premium", lambda: premium(spot_bars)), ("macro", lambda: macro(now_s))):
        try:
            out[key] = fn()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{key}({str(e)[:60]})")
    out["errors"] = errors
    return out


# ---------- 요약 줄 ----------
def _chg(v, prev, kind):
    if v is None or prev is None:
        return ""
    if kind == "bp":
        return f"(24h {(v - prev) * 100:+.0f}bp)"
    return f"(24h {(v / prev - 1) * 100:+.1f}%)"


def render(x):
    if not x:
        return []
    L = []
    c = x.get("cme")
    if c and c.get("ann_pct") is not None:
        ago = f" (24h 전 연 {c['ann_24h_ago']:+.1f}%)" if c.get("ann_24h_ago") is not None else ""
        st = " · ⏸ CME 휴장(가격 정지)" if c.get("stale") else ""
        L.append(f"- CME 베이시스({c['symbol']}, 만기 {c['expiry'][5:].replace('-', '/')} · {c['days']}일): 선물 {c['fut']:,.0f} · "
                 f"현물 {c['spot']:,.0f} · {c['basis_pct']:+.2f}% · 연 {c['ann_pct']:+.1f}%{ago}{st}")
    last = x.get("cme_last")
    if last and not c:
        L.append(f"- CME 베이시스: 확인 불가 · 마지막 저장 {datetime.fromtimestamp(last['fut_time'], ET):%m/%d %H:%M} ET "
                 f"{last['symbol']} 연 {last['ann_pct']:+.1f}%(참고, 판단 제외)")
    p = x.get("premium")
    if p:
        adj = f"{p['adj_pct']:+.3f}%" if p.get("adj_pct") is not None else "확인 불가"
        avg = f" · 24h 평균 {p['adj_24h_avg']:+.3f}%" if p.get("adj_24h_avg") is not None else ""
        L.append(f"- 코인베이스 프리미엄(vs {p['src']} BTC-USDT, USDT {p.get('usdt_usd') or 0:.4f} 보정): {adj}{avg}"
                 f" · 보정 전 {p['raw_pct']:+.3f}%")
    m = x.get("macro") or {}
    parts = []
    for key, name, fmt, kind in (("dxy", "달러 인덱스", "{:.2f}", "pct"), ("us10y", "미 10년물", "{:.2f}%", "bp"),
                                 ("nq", "나스닥100 선물", "{:,.0f}", "pct")):
        d = m.get(key)
        if d and d.get("v") is not None:
            parts.append(f"{name} {fmt.format(d['v'])}{_chg(d['v'], d.get('prev'), kind)}")
    if parts:
        L.append("- 매크로: " + " · ".join(parts))
    if x.get("errors"):
        L.append("- 시장 간 조회 실패: " + ", ".join(x["errors"]))
    return L
