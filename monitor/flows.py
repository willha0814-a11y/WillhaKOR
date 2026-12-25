"""수급 데이터 (1시간마다): 현물 ETF 순유입(Farside), 거래소 순유입(Coin Metrics), OKX 펀딩·롱숏 비율,
시장 간 참고값(CME 베이시스·코인베이스 프리미엄·매크로, monitor/xmarket.py), 거래소별 롱/숏 비율(monitor/positioning.py).

모두 공개 페이지/API(키 불필요). 실패해도 나머지 모니터는 그대로 돈다.
"""
import re
import time
from datetime import datetime, timedelta, timezone

import requests

UA = {"User-Agent": "Mozilla/5.0 (btc-swing-monitor)"}


def _get(url, params=None, as_json=True, tries=2):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=25)
            r.raise_for_status()
            return r.json() if as_json else r.text
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


# ---------- ETF (Farside) ----------
def _num(s):
    s = s.replace(",", "").replace("&nbsp;", "").strip()
    if s in ("", "-"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    try:
        v = float(s.strip("()"))
    except ValueError:
        return None
    return -v if neg else v


def parse_farside(html):
    """Farside /btc/ 표 → [{date, total, ibit}] 오래된 순 ($M). 값이 비어 있는 날(미집계)은 제외."""
    clean = lambda x: re.sub(r"<.*?>", "", x).replace("&nbsp;", "").strip()  # noqa: E731
    rows = []
    header = None
    for tr in re.findall(r"<tr.*?</tr>", html, re.S):
        cells = [clean(c) for c in re.findall(r"<t[hd].*?</t[hd]>", tr, re.S)]
        if not cells:
            continue
        if "IBIT" in cells and header is None:
            header = cells
            continue
        try:
            d = datetime.strptime(cells[0], "%d %b %Y").date()
        except ValueError:
            continue
        total = _num(cells[-1])
        if total is None:
            continue
        # 당일 미집계 행: Farside가 펀드 칸을 비우고 합계만 0.0으로 표시 → 제외
        if total == 0 and all(_num(c) in (None, 0) for c in cells[1:-1]):
            continue
        ibit = _num(cells[header.index("IBIT")]) if header and len(cells) == len(header) else None
        rows.append({"date": d.isoformat(), "total": total, "ibit": ibit})
    rows.sort(key=lambda r: r["date"])
    return rows


def summarize_etf(rows):
    """거래일 기준 1·3·5·7일 합 (12/13 사용자 지시: 3·5·7일 모니터링)."""
    s = lambda n: round(sum(r["total"] for r in rows[-n:]), 1)  # noqa: E731
    return {
        "last": rows[-1],
        "sum3": s(3), "sum5": s(5), "sum7": s(7),
        "days": rows[-7:],
        "streak": _streak([r["total"] for r in rows]),
    }


def etf_flows():
    rows = parse_farside(_get("https://farside.co.uk/btc/", as_json=False))
    if not rows:
        raise RuntimeError("Farside 표 파싱 실패")
    return summarize_etf(rows)


def _streak(vals):
    """마지막 값과 같은 부호가 연속된 일수 (+ 유입 / − 유출)."""
    if not vals:
        return 0
    sgn = 1 if vals[-1] > 0 else -1 if vals[-1] < 0 else 0
    n = 0
    for v in reversed(vals):
        if sgn and (v > 0) - (v < 0) == sgn:
            n += 1
        else:
            break
    return n * sgn


# ---------- 거래소 순유입 (Coin Metrics 커뮤니티) ----------
def exchange_flows(now_s):
    start = (datetime.fromtimestamp(now_s, timezone.utc) - timedelta(days=40)).strftime("%Y-%m-%d")
    d = _get("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics",
             {"assets": "btc", "metrics": "FlowInExNtv,FlowOutExNtv", "frequency": "1d",
              "start_time": start, "page_size": 100})["data"]
    rows = [{"date": x["time"][:10], "net": float(x["FlowInExNtv"]) - float(x["FlowOutExNtv"]),
             "inflow": float(x["FlowInExNtv"])} for x in d if x.get("FlowInExNtv") and x.get("FlowOutExNtv")]
    if len(rows) < 10:
        raise RuntimeError("Coin Metrics 데이터 부족")
    return summarize_netflow(rows)


OUTLIER_BTC = 100_000   # 하루 순유입 절댓값이 이 이상이면 원자료 이상(지갑 재분류 등) 의심 — 표시만


def summarize_netflow(rows):
    nets = [r["net"] for r in rows]
    base = nets[-31:-1] if len(nets) > 31 else nets[:-1]
    mu = sum(base) / len(base)
    sd = (sum((x - mu) ** 2 for x in base) / max(len(base) - 1, 1)) ** 0.5 or 1.0
    infl = [r["inflow"] for r in rows]
    ib = infl[-31:-1] if len(infl) > 31 else infl[:-1]
    return {
        "date": rows[-1]["date"], "net_btc": round(nets[-1]), "net7_btc": round(sum(nets[-7:])),
        "z30": round((nets[-1] - mu) / sd, 2),
        "inflow_btc": round(infl[-1]), "inflow_x30": round(infl[-1] / (sum(ib) / len(ib)), 2) if ib else None,
        "outliers": sum(1 for x in nets[-31:] if abs(x) >= OUTLIER_BTC),
    }


# ---------- OKX (교차 확인) ----------
def okx():
    f = _get("https://www.okx.com/api/v5/public/funding-rate", {"instId": "BTC-USDT-SWAP"})["data"][0]
    ls = _get("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio",
              {"ccy": "BTC", "period": "1D"})["data"]
    ratios = [float(x[1]) for x in ls]  # 최신 순
    out = {
        "funding_8h_pct": float(f["fundingRate"]) * 100,
        "ls_ratio": ratios[0] if ratios else None,
        "ls_ratio_7d_ago": ratios[7] if len(ratios) > 7 else None,
    }
    # 상위 트레이더(OKX 정의: 포지션 규모 상위 사용자) = '고래' 참고값. 실패해도 전체 계정비는 유지
    for key, path in (("top_pos", "long-short-position-ratio-contract-top-trader"),
                      ("top_acct", "long-short-account-ratio-contract-top-trader")):
        try:
            d = _get(f"https://www.okx.com/api/v5/rubik/stat/contracts/{path}",
                     {"instId": "BTC-USDT-SWAP", "period": "1D"}, tries=1)["data"]
            v = [float(x[1]) for x in d]  # 최신 순
            out[key] = v[0] if v else None
            out[key + "_7d_ago"] = v[7] if len(v) > 7 else None
        except Exception:  # noqa: BLE001
            out[key] = None
    return out


def collect(now_s):
    out, errors = {"ts": now_s}, []
    from . import capital, positioning, xmarket
    for key, fn in (("etf", etf_flows), ("exch", lambda: exchange_flows(now_s)), ("okx", okx),
                    ("xmkt", lambda: xmarket.collect(now_s)), ("lsr", lambda: positioning.collect(now_s)),
                    ("stable", capital.stable), ("cot", capital.cot)):
        try:
            out[key] = fn()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{key}({str(e)[:80]})")
    out["errors"] = errors
    return out
