"""유동성·종합 방향 점수 (2026-12-10 사용자 지시: 유동성 지표 포함 종합 방향 판단 · 기록 후 검증).

수집(매 실행, 키 불필요 공개 API · 실패해도 모니터는 계속):
- 호가: Coinbase BTC-USD L2 → 현재가 ±0.5%·±1% 매수/매도 잔량(BTC)·불균형
- 청산: OKX BTC-USDT 무기한 청산 체결(최근 100건) → data/liq.json에 5시간 누적, 1h·4h 롱/숏 청산 $
- 시장가 주도: OKX 계약 시장가 매수·매도 거래량(1H) → 4h·24h 매수 비중
- 거래소별 보강(2026-12-24, 표시만): 게이트 청산 $·시장가, 비트겟 시장가 → out['multi'].
  종합 방향 점수와 direction_log는 검증 연속성을 위해 계속 OKX 값만 쓴다

계산(외부 호출 없음):
- 종합 방향 점수 = 추세(일봉 MA50·200) + 구조(4H 고·저점 높낮이) + 수급(시장가 주도·호가·청산·OI 4h 투표) → −3~+3
- 4H 거래량 배수(마감 봉 ÷ 120봉 중앙값). 12/10 백테스트: 저항 숏은 거래량 ≥1.5배 봉에서만 양 구간 +(참고)
- 4H 마감마다 data/direction_log.csv 1행 → `python -m monitor.liquidity eval` 로 점수별 이후 4h·24h·72h 수익률 집계

규칙(진입·필터)에는 쓰지 않는다. 검증 전 참고·기록용.
"""
import csv
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "output"
UA = {"User-Agent": "Mozilla/5.0 (btc-swing-monitor)"}
OKX_CTVAL_BTC = 0.01            # BTC-USDT-SWAP 1계약 = 0.01 BTC
LOG_FIELDS = ["t_close", "et", "price", "trend", "structure", "flow", "total", "vol_x", "taker_buy_4h",
              "book_imb_1pct", "liq_long_4h", "liq_short_4h", "oi_4h_type", "funding", "okx_funding"]


def _get(url, params=None, tries=2):
    import requests
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=20)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


# ---------- 순수 계산 ----------
def book_depth(bids, asks):
    """bids/asks: [[price, size, ...], ...] (문자열 가능) → 중간가 기준 ±0.5%·±1% 잔량과 불균형."""
    b = [(float(x[0]), float(x[1])) for x in bids]
    a = [(float(x[0]), float(x[1])) for x in asks]
    if not b or not a:
        raise ValueError("호가 비어 있음")
    mid = (max(p for p, _ in b) + min(p for p, _ in a)) / 2
    out = {"mid": round(mid, 1)}
    for pct, key in ((0.5, "05"), (1.0, "1")):
        bs = sum(s for p, s in b if p >= mid * (1 - pct / 100))
        as_ = sum(s for p, s in a if p <= mid * (1 + pct / 100))
        out[f"bid_{key}"] = round(bs, 2)
        out[f"ask_{key}"] = round(as_, 2)
        out[f"imb_{key}"] = round((bs - as_) / (bs + as_), 3) if bs + as_ else 0.0
    return out


def merge_liq(old, new_events, now_s, keep_s=5 * 3600):
    """청산 이벤트 누적(중복 제거, 5시간 보관 · 저장소 용량). 이벤트 = {ts, side: 'long'|'short', usd}."""
    seen, out = set(), []
    for e in list(old) + list(new_events):
        k = (e["ts"], e["side"], round(e["usd"], 2))
        if k in seen or e["ts"] < (now_s - keep_s) * 1000:
            continue
        seen.add(k)
        out.append(e)
    return sorted(out, key=lambda e: e["ts"])


def liq_sums(events, now_s):
    out = {}
    for h in (1, 4):
        t0 = (now_s - h * 3600) * 1000
        out[f"long_{h}h"] = round(sum(e["usd"] for e in events if e["ts"] >= t0 and e["side"] == "long"))
        out[f"short_{h}h"] = round(sum(e["usd"] for e in events if e["ts"] >= t0 and e["side"] == "short"))
    return out


def parse_okx_liq(data):
    ev = []
    for blk in data or []:
        for d in blk.get("details", []):
            try:
                side = "long" if d.get("posSide") == "long" or (d.get("posSide") in ("net", "") and d.get("side") == "sell") else "short"
                ev.append({"ts": int(d["ts"]), "side": side, "usd": float(d["sz"]) * OKX_CTVAL_BTC * float(d["bkPx"])})
            except (KeyError, ValueError):
                continue
    return ev


def taker_ratio(rows, now_s):
    """rows: [[ts_ms, sellVol, buyVol], ...] → 최근 4h·24h 시장가 매수 비중(0~1)."""
    r = sorted(((int(x[0]), float(x[1]), float(x[2])) for x in rows), key=lambda x: x[0])
    out = {}
    for h in (4, 24):
        t0 = (now_s - h * 3600) * 1000
        s = sum(x[1] for x in r if x[0] >= t0)
        b = sum(x[2] for x in r if x[0] >= t0)
        out[f"buy_{h}h"] = round(b / (b + s), 3) if b + s else None
    return out


def parse_gate(rows, now_s, h=4):
    """게이트 contract_stats 1시간 행 → 최근 h시간 청산 $·시장가 매수 비중."""
    r = [x for x in rows if x["time"] >= now_s - h * 3600]
    if not r:
        raise ValueError("최근 행 없음")
    s = lambda k: sum(float(x.get(k) or 0) for x in r)  # noqa: E731
    b, a = s("long_taker_size"), s("short_taker_size")
    return {"long": round(s("long_liq_usd_new")), "short": round(s("short_liq_usd_new")),
            "buy": round(b / (a + b), 3) if a + b else None}


def multi_exchange(gate, bitget, okx_liq, okx_taker):
    """4시간 거래소별 값. 청산은 받은 거래소만 합하고 이름을 함께 남긴다."""
    liq = {}
    if okx_liq:
        liq["OKX"] = (okx_liq["long_4h"], okx_liq["short_4h"])
    if gate:
        liq["게이트"] = (gate["long"], gate["short"])
    tk = {"OKX": (okx_taker or {}).get("buy_4h"), "비트겟": bitget, "게이트": (gate or {}).get("buy")}
    return {"liq_ex": list(liq), "liq_long_4h": sum(v[0] for v in liq.values()), "liq_short_4h": sum(v[1] for v in liq.values()),
            "taker_4h": {k: v for k, v in tk.items() if v is not None}}


def vol_multiple(done4, n=120):
    if len(done4) < 20:
        return None
    vols = [b["v"] for b in done4[-n:]]
    med = statistics.median(vols)
    return round(done4[-1]["v"] / med, 2) if med else None


def structure_score(done4, swings_fn, k=2):
    sw = swings_fn(done4[-60:], k)
    hs = [p for _, kind, p, _ in sw if kind == "H"][-2:]
    ls = [p for _, kind, p, _ in sw if kind == "L"][-2:]
    if len(hs) < 2 or len(ls) < 2:
        return 0
    if hs[1] > hs[0] and ls[1] > ls[0]:
        return 1
    if hs[1] < hs[0] and ls[1] < ls[0]:
        return -1
    return 0


def direction(price, daily, done4, swings_fn, oi4_type=None, liq=None, taker=None, book=None):
    """종합 방향 점수. 각 축 −1/0/+1, 합계 −3~+3. 수급은 투표 합이 ±2 이상일 때만 ±1."""
    ma50, ma200 = (daily or {}).get("ma50"), (daily or {}).get("ma200")
    trend = 0
    if ma50 and ma200:
        trend = 1 if price > ma50 and price > ma200 else -1 if price < ma50 and price < ma200 else 0
    structure = structure_score(done4, swings_fn) if done4 else 0
    votes, why = 0, []
    if taker and taker.get("buy_4h") is not None:
        v = 1 if taker["buy_4h"] >= 0.53 else -1 if taker["buy_4h"] <= 0.47 else 0
        votes += v
        why.append(f"시장가 매수 {taker['buy_4h'] * 100:.0f}%({v:+d})")
    if book and book.get("imb_1") is not None:
        v = 1 if book["imb_1"] >= 0.15 else -1 if book["imb_1"] <= -0.15 else 0
        votes += v
        why.append(f"호가 ±1% 불균형 {book['imb_1']:+.2f}({v:+d})")
    if liq:
        lg, sh = liq.get("long_4h", 0), liq.get("short_4h", 0)
        v = 1 if sh > 2 * lg and sh >= 1e6 else -1 if lg > 2 * sh and lg >= 1e6 else 0
        votes += v
        why.append(f"청산 4h 롱 ${lg / 1e6:.1f}M·숏 ${sh / 1e6:.1f}M({v:+d})")
    if oi4_type:
        v = {"가격↑OI↑": 1, "가격↓OI↑": -1}.get(oi4_type, 0)
        votes += v
        why.append(f"OI 4h {oi4_type}({v:+d})")
    flow = 1 if votes >= 2 else -1 if votes <= -2 else 0
    total = trend + structure + flow
    label = "상승 우위" if total >= 2 else "하락 우위" if total <= -2 else "중립"
    return {"trend": trend, "structure": structure, "flow": flow, "flow_votes": votes, "total": total,
            "label": label, "why": why}


def render(liq_block, dirn, vol_x):
    L = []
    if dirn:
        L.append(f"- 종합 방향(검증 전 참고) {dirn['total']:+d} {dirn['label']} = 추세 {dirn['trend']:+d} · 구조 {dirn['structure']:+d} · 수급 {dirn['flow']:+d}"
                 + (f" (투표 {dirn['flow_votes']:+d}: {' / '.join(dirn['why'])})" if dirn.get("why") else ""))
    if vol_x is not None:
        L.append(f"- 4H 거래량 {vol_x:.2f}배(마감 봉 ÷ 20일 중앙값) · 1.5배 이상이면 저항 숏 백테스트 양 구간 +(12/10, 참고)")
    if liq_block:
        b = liq_block.get("book")
        if b:
            L.append(f"- 호가(Coinbase) ±0.5% 매수 {b['bid_05']:.1f}/매도 {b['ask_05']:.1f} BTC · ±1% 매수 {b['bid_1']:.1f}/매도 {b['ask_1']:.1f} BTC (불균형 {b['imb_1']:+.2f})")
        q = liq_block.get("liq")
        if q:
            L.append(f"- 청산(OKX BTC-USDT) 1h 롱 ${q['long_1h'] / 1e6:.2f}M·숏 ${q['short_1h'] / 1e6:.2f}M / 4h 롱 ${q['long_4h'] / 1e6:.2f}M·숏 ${q['short_4h'] / 1e6:.2f}M")
        tk = liq_block.get("taker")
        if tk and tk.get("buy_4h") is not None:
            L.append(f"- 시장가 매수 비중(OKX 계약) 4h {tk['buy_4h'] * 100:.1f}% · 24h {(tk.get('buy_24h') or 0) * 100:.1f}%")
        m = liq_block.get("multi") or {}
        if len(m.get("liq_ex") or []) > 1:
            L.append(f"- 청산 합계({'+'.join(m['liq_ex'])}) 4h 롱 ${m['liq_long_4h'] / 1e6:.2f}M·숏 ${m['liq_short_4h'] / 1e6:.2f}M")
        if len(m.get("taker_4h") or {}) > 1:
            L.append("- 시장가 매수 비중 4h(거래소별) " + " · ".join(f"{k} {v * 100:.1f}%" for k, v in m["taker_4h"].items()))
        if liq_block.get("errors"):
            L.append("- 유동성 조회 실패: " + ", ".join(liq_block["errors"]))
    return L


# ---------- 수집 ----------
def collect(now_s, data_dir=DATA):
    out, errors = {"ts": now_s}, []
    try:
        bk = _get("https://api.exchange.coinbase.com/products/BTC-USD/book", {"level": 2})
        out["book"] = book_depth(bk["bids"], bk["asks"])
    except Exception as e:  # noqa: BLE001
        errors.append(f"호가({str(e)[:60]})")
    p = Path(data_dir) / "liq.json"
    try:
        old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    except Exception:  # noqa: BLE001
        old = []
    try:
        d = _get("https://www.okx.com/api/v5/public/liquidation-orders",
                 {"instType": "SWAP", "uly": "BTC-USDT", "state": "filled"})["data"]
        old = merge_liq(old, parse_okx_liq(d), now_s)
        p.write_text(json.dumps(old), encoding="utf-8")
        out["liq"] = liq_sums(old, now_s)
    except Exception as e:  # noqa: BLE001
        errors.append(f"청산({str(e)[:60]})")
    try:
        d = _get("https://www.okx.com/api/v5/rubik/stat/taker-volume",
                 {"ccy": "BTC", "instType": "CONTRACTS", "period": "1H"})["data"]
        out["taker"] = taker_ratio(d, now_s)
    except Exception as e:  # noqa: BLE001
        errors.append(f"시장가 주도({str(e)[:60]})")
    gate = bitget = None
    try:
        gate = parse_gate(_get("https://api.gateio.ws/api/v4/futures/usdt/contract_stats",
                               {"contract": "BTC_USDT", "interval": "1h", "limit": 6}), now_s)
    except Exception as e:  # noqa: BLE001
        errors.append(f"게이트({str(e)[:60]})")
    try:
        d = _get("https://api.bitget.com/api/v2/mix/market/taker-buy-sell", {"symbol": "BTCUSDT", "period": "1h"})["data"]
        bitget = taker_ratio([[x["ts"], x["sellVolume"], x["buyVolume"]] for x in d], now_s)["buy_4h"]
    except Exception as e:  # noqa: BLE001
        errors.append(f"비트겟({str(e)[:60]})")
    out["multi"] = multi_exchange(gate, bitget, out.get("liq"), out.get("taker"))
    out["errors"] = errors
    return out


# ---------- 기록·검증 ----------
def log_row(path, t_close, price, dirn, vol_x, liq_block, oi4_type, funding, okx_funding):
    path = Path(path)
    new = not path.exists()
    if not new:
        with path.open(encoding="utf-8") as f:
            if any(r.get("t_close") == str(t_close) for r in csv.DictReader(f)):
                return False
    lb = liq_block or {}
    row = {"t_close": t_close, "et": datetime.fromtimestamp(t_close, ET).strftime("%m/%d %H:%M"), "price": round(price),
           "trend": dirn["trend"], "structure": dirn["structure"], "flow": dirn["flow"], "total": dirn["total"],
           "vol_x": vol_x, "taker_buy_4h": (lb.get("taker") or {}).get("buy_4h"),
           "book_imb_1pct": (lb.get("book") or {}).get("imb_1"),
           "liq_long_4h": (lb.get("liq") or {}).get("long_4h"), "liq_short_4h": (lb.get("liq") or {}).get("short_4h"),
           "oi_4h_type": oi4_type, "funding": funding, "okx_funding": okx_funding}
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    return True


def evaluate(log_rows, bars1h, horizons=(4, 24, 72)):
    """점수별 이후 수익률(%) 평균·적중률(점수 방향과 같은 방향으로 움직인 비율)."""
    closes = {b["t"] + 3600: b["c"] for b in bars1h}   # 봉 마감 시각 → 종가
    ts = sorted(closes)
    res = {}
    for r in log_rows:
        t0, tot = int(r["t_close"]), int(r["total"])
        p0 = float(r["price"])
        for h in horizons:
            t1 = t0 + h * 3600
            if t1 > ts[-1]:
                continue
            p1 = closes.get(t1) or closes[min(ts, key=lambda x: abs(x - t1))]
            ret = (p1 / p0 - 1) * 100
            g = res.setdefault((tot, h), [])
            g.append(ret)
    out = []
    for (tot, h), v in sorted(res.items()):
        hit = sum(1 for x in v if (x > 0) == (tot > 0)) / len(v) if tot != 0 else None
        out.append({"total": tot, "h": h, "n": len(v), "mean_pct": round(sum(v) / len(v), 2),
                    "hit": None if hit is None else round(hit, 2)})
    return out


def main(argv):
    if argv[:1] != ["eval"]:
        print("사용: python -m monitor.liquidity eval")
        return 1
    p = DATA / "direction_log.csv"
    if not p.exists():
        print("기록 없음(data/direction_log.csv)")
        return 0
    rows = list(csv.DictReader(p.open(encoding="utf-8")))
    bars = json.loads((OUT / "bars_1h.json").read_text(encoding="utf-8"))
    res = evaluate(rows, bars)
    print(f"종합 방향 점수 검증 · 기록 {len(rows)}행")
    print("| 점수 | 이후 | n | 평균 수익률 | 같은 방향 비율 |")
    print("|---|---|---|---|---|")
    for x in res:
        hit = "-" if x["hit"] is None else f"{x['hit'] * 100:.0f}%"
        print(f"| {x['total']:+d} | {x['h']}h | {x['n']} | {x['mean_pct']:+.2f}% | {hit} |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
