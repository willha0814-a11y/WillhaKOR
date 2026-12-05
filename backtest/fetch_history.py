"""백테스트용 과거 데이터 + 신규 데이터 소스 탐색 (GitHub Actions에서 1회 실행)."""
import csv, json, time, sys
from datetime import datetime, timezone
import requests

UA = {"User-Agent": "btc-swing-monitor-backtest/1.0"}
OUT = "backtest/data"
START = int(datetime(2022, 12, 1, tzinfo=timezone.utc).timestamp())
NOW = int(time.time()) // 3600 * 3600


def get(url, params=None, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url} {params}: {last}")


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def coinbase_1h():
    rows, t = {}, START
    while t < NOW:
        t2 = min(t + 300 * 3600, NOW)
        for ts, lo, hi, op, cl, vol in get("https://api.exchange.coinbase.com/products/BTC-USD/candles",
                                           {"granularity": 3600, "start": iso(t), "end": iso(t2)}):
            rows[int(ts)] = (int(ts), op, hi, lo, cl, round(vol, 3))
        t = t2
        time.sleep(0.4)
    with open(f"{OUT}/coinbase_1h.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["t", "o", "h", "l", "c", "v"])
        for k in sorted(rows): w.writerow(rows[k])
    print("coinbase rows", len(rows))


def deribit_funding():
    rows, t = {}, START
    while t < NOW:
        t2 = min(t + 700 * 3600, NOW)
        res = get("https://www.deribit.com/api/v2/public/get_funding_rate_history",
                  {"instrument_name": "BTC-PERPETUAL", "start_timestamp": t * 1000, "end_timestamp": t2 * 1000})["result"]
        for x in res:
            rows[x["timestamp"] // 1000] = (x["timestamp"] // 1000, x.get("interest_8h"), x.get("index_price"))
        t = t2
        time.sleep(0.3)
    with open(f"{OUT}/deribit_funding_1h.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["t", "interest_8h", "index_price"])
        for k in sorted(rows): w.writerow(rows[k])
    print("funding rows", len(rows))


def deribit_dvol():
    rows, t = {}, START
    while t < NOW:
        t2 = min(t + 900 * 3600, NOW)
        res = get("https://www.deribit.com/api/v2/public/get_volatility_index_data",
                  {"currency": "BTC", "start_timestamp": t * 1000, "end_timestamp": t2 * 1000, "resolution": "3600"})["result"]["data"]
        for d in res:
            rows[d[0] // 1000] = (d[0] // 1000, d[4])
        t = t2
        time.sleep(0.3)
    with open(f"{OUT}/deribit_dvol_1h.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["t", "dvol"])
        for k in sorted(rows): w.writerow(rows[k])
    print("dvol rows", len(rows))


PROBES = {
    "farside_etf": "https://farside.co.uk/bitcoin-etf-flow-all-data/",
    "farside_btc": "https://farside.co.uk/btc/",
    "coinmetrics_flows": "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc&metrics=FlowInExNtv,FlowOutExNtv&frequency=1d&page_size=5",
    "coinmetrics_catalog": "https://community-api.coinmetrics.io/v4/catalog/asset-metrics?assets=btc",
    "blockchain_info": "https://api.blockchain.info/charts/transaction-fees?timespan=5days&format=json",
    "mempool": "https://mempool.space/api/v1/fees/recommended",
    "coinglass_etf": "https://open-api.coinglass.com/public/v2/etf/bitcoin/flow-history",
    "sosovalue": "https://api.sosovalue.xyz/openapi/v2/etf/historicalInflowChart",
    "defillama_stables": "https://stablecoins.llama.fi/stablecoincharts/all?stablecoin=1",
    "bitbo_etf": "https://bitbo.io/treasuries/etf-flows/",
    "theblock_etf": "https://www.theblock.co/data/etfs/bitcoin-etf/spot-bitcoin-etf-flows",
    "coinbase_premium_ref": "https://api.exchange.coinbase.com/products/BTC-USDT/ticker",
    "kraken": "https://api.kraken.com/0/public/Ticker?pair=XBTUSD",
    "okx_funding": "https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=3",
    "bybit_funding": "https://api.bybit.com/v5/market/funding/history?category=linear&symbol=BTCUSDT&limit=3",
    "binance_funding": "https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=3",
    "okx_ls_ratio": "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=BTC&period=1H",
    "hyperliquid": "https://api.hyperliquid.xyz/info",
}


def probes():
    res = {}
    for k, u in PROBES.items():
        try:
            if k == "hyperliquid":
                r = requests.post(u, json={"type": "metaAndAssetCtxs"}, headers=UA, timeout=20)
            else:
                r = requests.get(u, headers={**UA, "Accept": "text/html,application/json"}, timeout=20)
            res[k] = {"status": r.status_code, "len": len(r.text), "head": r.text[:4000]}
        except Exception as e:  # noqa
            res[k] = {"status": "ERR", "err": str(e)[:300]}
        time.sleep(0.5)
    json.dump(res, open(f"{OUT}/probes.json", "w"), ensure_ascii=False, indent=1)
    print({k: v["status"] for k, v in res.items()})


if __name__ == "__main__":
    import os
    os.makedirs(OUT, exist_ok=True)
    for fn in (probes, coinbase_1h, deribit_funding, deribit_dvol):
        try:
            fn()
        except Exception as e:  # noqa
            print("FAIL", fn.__name__, e, file=sys.stderr)
