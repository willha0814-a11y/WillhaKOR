"""거래소 합산 OI (BTC 무기한, 매 실행): 1등급 거래소 바스켓의 미결제약정 합계·변화·비중·OI 가중 펀딩.

바스켓(고정, 2026-12-16 GitHub Actions 접근 확인):
- 직접 API: OKX(USDT·USD 무기한) · 비트겟 · 게이트 · 하이퍼리퀴드 · 크라켄 선물 · 데리빗(메인 ticker 값 재사용)
- 코인게코 파생 API 경유: 바이낸스 · 바이빗 (미국 서버에서 직접 접근이 막혀 있어 집계값을 쓴다, 몇 분 지연 가능)
코인게코 전체 합계에는 OI가 부풀려졌다는 의심을 받는 군소 거래소가 섞여 있어 쓰지 않는다.

변화율은 BTC 수량 기준(가격 효과 제거)이며, 두 시점 모두 값이 있는 거래소끼리만 비교한다(누락 거래소가 있어도 왜곡 없음).
과거 기록은 data/oi_agg.json에 매 실행 쌓는다(8일 보관). 참고 표시용이며 매매 신호에 쓰지 않는다.
"""
import json
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (btc-swing-monitor)"}
KEEP_S = 8 * 86400
WINDOWS = (("1h", 3600, 900), ("4h", 4 * 3600, 1800), ("24h", 86400, 2700), ("7d", 7 * 86400, 5400))
NAMES = ["바이낸스", "바이빗", "OKX", "비트겟", "게이트", "하이퍼리퀴드", "데리빗", "크라켄"]
CG_MARKETS = {"Binance (Futures)": "바이낸스", "Bybit (Futures)": "바이빗"}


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


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------- 파싱 (외부 호출 없음) · 반환 {"btc", "funding"(%/8h 또는 None)} ----------
def parse_coingecko(rows):
    """코인게코 /derivatives → {거래소: {btc, funding}} (BTC 무기한만, 같은 거래소 여러 계약 합산, 펀딩은 OI 가중)."""
    acc = {}
    for x in rows or []:
        name = CG_MARKETS.get(x.get("market"))
        if not name or x.get("index_id") != "BTC" or x.get("contract_type") != "perpetual":
            continue
        oi, px = _f(x.get("open_interest")), _f(x.get("price"))
        if not oi or not px:
            continue
        a = acc.setdefault(name, {"usd": 0.0, "fw": 0.0, "fu": 0.0})
        a["usd"] += oi
        fr = _f(x.get("funding_rate"))            # 코인게코 funding_rate 단위 = %
        if fr is not None:
            a["fw"] += fr * oi
            a["fu"] += oi
        a["px"] = px
    return {k: {"btc": v["usd"] / v["px"], "funding": (v["fw"] / v["fu"]) if v["fu"] else None} for k, v in acc.items()}


def parse_okx(oi_rows, funding_row):
    btc = sum(_f(r.get("oiCcy")) or 0 for r in oi_rows or [])
    fr = _f((funding_row or {}).get("fundingRate"))
    return {"btc": btc, "funding": fr * 100 if fr is not None else None} if btc else None


def parse_bitget(oi_data, fund_rows):
    size = _f(((oi_data or {}).get("openInterestList") or [{}])[0].get("size"))
    if isinstance(fund_rows, dict):
        fund_rows = [fund_rows]
    fr = _f(((fund_rows or [{}])[0]).get("fundingRate"))
    return {"btc": size, "funding": fr * 100 if fr is not None else None} if size else None


def parse_gate(c):
    pos, mult = _f(c.get("position_size")), _f(c.get("quanto_multiplier"))
    fr = _f(c.get("funding_rate"))
    return {"btc": pos * mult, "funding": fr * 100 if fr is not None else None} if pos and mult else None


def parse_hyperliquid(meta):
    names = [a["name"] for a in meta[0]["universe"]]
    ctx = meta[1][names.index("BTC")]
    fr = _f(ctx.get("funding"))                    # 1시간 비율 → 8시간 %
    return {"btc": _f(ctx.get("openInterest")), "funding": fr * 8 * 100 if fr is not None else None}


def parse_kraken(tickers):
    for t in tickers or []:
        if t.get("symbol") == "PF_XBTUSD":
            return {"btc": _f(t.get("openInterest")), "funding": None}   # 크라켄 펀딩 단위가 달라 제외(비중 1% 미만)
    return None


# ---------- 계산 ----------
def _near(hist, t, tol):
    best = None
    for h in hist:
        d = abs(h["t"] - t)
        if d <= tol and (best is None or d < abs(best["t"] - t)):
            best = h
    return best


def oi_type(oc, pc, eps=0.3):
    if abs(oc) < eps and abs(pc) < eps:
        return "중립"
    if pc >= 0:
        return "가격↑OI↑" if oc >= 0 else "가격↑OI↓"
    return "가격↓OI↑" if oc >= 0 else "가격↓OI↓"


def changes(hist, now_entry):
    out = {}
    for key, sec, tol in WINDOWS:
        old = _near(hist, now_entry["t"] - sec, tol)
        if not old:
            out[key] = None
            continue
        common = [k for k, v in now_entry["ex"].items() if v and (old["ex"].get(k) or 0) > 0]
        a = sum(now_entry["ex"][k] for k in common)
        b = sum(old["ex"][k] for k in common)
        if not b:
            out[key] = None
            continue
        oc = (a / b - 1) * 100
        pc = (now_entry["p"] / old["p"] - 1) * 100 if old.get("p") else 0.0
        out[key] = {"oi": oc, "price": pc, "type": oi_type(oc, pc), "n": len(common)}
    return out


def build(ex, price, now_s, hist):
    """ex: {거래소: {btc, funding}} → 요약 블록과 갱신된 기록."""
    ex = {k: v for k, v in ex.items() if v and v.get("btc")}
    total_btc = sum(v["btc"] for v in ex.values())
    fw = [(v["btc"], v["funding"]) for v in ex.values() if v.get("funding") is not None]
    w_f = sum(b * f for b, f in fw) / sum(b for b, _ in fw) if fw else None
    entry = {"t": now_s, "p": price, "ex": {k: round(v["btc"], 2) for k, v in ex.items()}}
    hist = [h for h in hist if now_s - h["t"] <= KEEP_S and h["t"] < now_s] + [entry]
    share = sorted(((k, v["btc"] / total_btc * 100) for k, v in ex.items()), key=lambda x: -x[1]) if total_btc else []
    block = {"ts": now_s, "total_btc": total_btc, "total_usd": total_btc * price, "w_funding": w_f,
             "share": share, "funding": {k: v.get("funding") for k, v in ex.items()},
             "missing": [n for n in NAMES if n not in ex], "chg": changes(hist[:-1], entry)}
    return block, hist


# ---------- 수집 ----------
def fetch_all(deribit_oi_usd=None, price=None):
    ex, errors = {}, []

    def okx():
        rows = []
        for inst in ("BTC-USDT-SWAP", "BTC-USD-SWAP"):
            rows += _get("https://www.okx.com/api/v5/public/open-interest", {"instType": "SWAP", "instId": inst})["data"]
        fr = _get("https://www.okx.com/api/v5/public/funding-rate", {"instId": "BTC-USDT-SWAP"})["data"][0]
        return parse_okx(rows, fr)

    def hyper():
        r = requests.post("https://api.hyperliquid.xyz/info", json={"type": "metaAndAssetCtxs"}, headers=UA, timeout=20)
        r.raise_for_status()
        return parse_hyperliquid(r.json())

    jobs = [
        ("코인게코", lambda: parse_coingecko(_get("https://api.coingecko.com/api/v3/derivatives"))),
        ("OKX", okx),
        ("비트겟", lambda: parse_bitget(
            _get("https://api.bitget.com/api/v2/mix/market/open-interest", {"symbol": "BTCUSDT", "productType": "usdt-futures"})["data"],
            _get("https://api.bitget.com/api/v2/mix/market/current-fund-rate", {"symbol": "BTCUSDT", "productType": "usdt-futures"})["data"])),
        ("게이트", lambda: parse_gate(_get("https://api.gateio.ws/api/v4/futures/usdt/contracts/BTC_USDT"))),
        ("하이퍼리퀴드", hyper),
        ("크라켄", lambda: parse_kraken(_get("https://futures.kraken.com/derivatives/api/v3/tickers")["tickers"])),
    ]
    for name, fn in jobs:
        try:
            v = fn()
            if name == "코인게코":
                ex.update(v or {})
            elif v:
                ex[name] = v
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}({str(e)[:50]})")
    if deribit_oi_usd and price:
        ex["데리빗"] = {"btc": deribit_oi_usd / price, "funding": None}   # 데리빗 펀딩은 별도 행(요약 '펀딩')에 이미 있음
    return ex, errors


def collect(now_s, data_dir, price, deribit_oi_usd=None):
    path = data_dir / "oi_agg.json"
    try:
        hist = json.loads(path.read_text(encoding="utf-8")).get("hist", [])
    except Exception:  # noqa: BLE001
        hist = []
    ex, errors = fetch_all(deribit_oi_usd, price)
    if not ex:
        return {"ts": now_s, "errors": errors or ["전체 실패"]}
    block, hist = build(ex, price, now_s, hist)
    block["errors"] = errors
    path.write_text(json.dumps({"hist": hist}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return block


# ---------- 요약 줄 ----------
def render(b):
    if not b:
        return []
    if not b.get("total_btc"):
        return ["- 합산 OI 조회 실패: " + ", ".join(b.get("errors") or [])]
    n = len(NAMES) - len(b["missing"])
    parts = []
    for key, _, _ in WINDOWS:
        c = b["chg"].get(key)
        parts.append(f"{key} {c['oi']:+.2f}%(가 {c['price']:+.2f}% → {c['type']})" if c else f"{key} 기록 쌓는 중")
    wf = f" · OI 가중 펀딩 {b['w_funding']:+.4f}%/8h" if b.get("w_funding") is not None else ""
    L = [f"- 합산 OI(BTC 무기한 {n}곳, BTC 수량 기준): ${b['total_usd'] / 1e9:.2f}B · {b['total_btc'] / 1e3:,.1f}k BTC{wf}",
         "  - 변화: " + " / ".join(parts),
         "  - 비중: " + " · ".join(f"{k} {s:.0f}%" for k, s in b["share"])
         + (f" · 누락 {', '.join(b['missing'])}" if b["missing"] else "")]
    if b.get("errors"):
        L.append("  - 합산 OI 일부 실패: " + ", ".join(b["errors"]))
    return L
