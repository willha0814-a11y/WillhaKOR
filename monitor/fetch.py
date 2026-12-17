"""공개 API에서 데이터를 가져온다 (계정·키 불필요, 읽기 전용)."""
import time
from datetime import datetime, timedelta, timezone

import requests

UA = {"User-Agent": "btc-swing-monitor/1.0"}
CB = "https://api.exchange.coinbase.com"
DB = "https://www.deribit.com/api/v2/public"


def _get(url, params=None, tries=3):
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


def candles(symbol, granularity, start, end):
    """Coinbase 캔들. 반환: [{t,o,h,l,c,v}] 오래된 순, 거래량 0 제외."""
    out = {}
    step = granularity * 300
    t = start
    while t < end:
        t2 = min(t + step, end)
        data = _get(
            f"{CB}/products/{symbol}/candles",
            {
                "granularity": granularity,
                "start": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": datetime.fromtimestamp(t2, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )
        for row in data:
            ts, low, high, op, cl, vol = row
            if vol and vol > 0:
                out[int(ts)] = {"t": int(ts), "o": op, "h": high, "l": low, "c": cl, "v": vol}
        t = t2
        time.sleep(0.35)
    return [out[k] for k in sorted(out)]


def ticker():
    r = _get(f"{DB}/ticker", {"instrument_name": "BTC-PERPETUAL"})["result"]
    return {
        "mark": r["mark_price"],
        "funding_8h_pct": r["funding_8h"] * 100,
        "oi_usd": r["open_interest"],
        "ts": r["timestamp"] // 1000,
    }


def dvol(now_s):
    r = _get(
        f"{DB}/get_volatility_index_data",
        {
            "currency": "BTC",
            "start_timestamp": (now_s - 26 * 3600) * 1000,
            "end_timestamp": now_s * 1000,
            "resolution": "3600",
        },
    )["result"]["data"]
    return [{"t": d[0] // 1000, "c": d[4]} for d in r]


def options():
    r = _get(f"{DB}/get_book_summary_by_currency", {"currency": "BTC", "kind": "option"})["result"]
    return [{"name": x["instrument_name"], "oi": x.get("open_interest") or 0} for x in r]


def fear_greed():
    r = _get("https://api.alternative.me/fng/", {"limit": 2})["data"]
    return [{"value": int(x["value"]), "label": x["value_classification"], "t": int(x["timestamp"])} for x in r]


def window(now_s, hours):
    end = now_s - now_s % 60
    return end - int(timedelta(hours=hours).total_seconds()), end


def flows(now_s):
    """ETF·거래소 순유입·OKX (1시간마다, monitor/flows.py)."""
    from . import flows as _f
    return _f.collect(now_s)


def liquidity(now_s, data_dir):
    """호가·청산·시장가 주도 (매 실행, monitor/liquidity.py)."""
    from . import liquidity as _l
    return _l.collect(now_s, data_dir)


def oi_agg(now_s, data_dir, price, deribit_oi_usd=None):
    """거래소 합산 OI (매 실행, monitor/oi_agg.py)."""
    from . import oi_agg as _o
    return _o.collect(now_s, data_dir, price, deribit_oi_usd)
