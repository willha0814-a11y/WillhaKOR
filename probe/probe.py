import requests, json, time
UA={"User-Agent":"Mozilla/5.0 (probe/1.0)"}
def get(name,url,params=None,pick=None):
    try:
        r=requests.get(url,params=params,headers=UA,timeout=20)
        s=r.status_code
        try: j=r.json()
        except Exception: j=r.text[:200]
        v=pick(j) if (pick and s==200) else (str(j)[:200])
        print(f"OK {s} {name}: {v}")
    except Exception as e:
        print(f"ERR {name}: {e}")
Y="https://query1.finance.yahoo.com/v8/finance/chart/{}"
def ymeta(j):
    r=j["chart"]["result"][0]; m=r["meta"]; q=r["indicators"]["quote"][0]["close"]
    c=[x for x in q if x is not None]
    return {k:m.get(k) for k in ("symbol","regularMarketPrice","regularMarketTime","exchangeName","instrumentType","expireDate","shortName","longName")} | {"n":len(c),"last":c[-1] if c else None}
for s in ["BTC=F","MBT=F","BTCZ26.CME","BTCF27.CME","BTCG27.CME","MBTF27.CME","MBTZ26.CME","DX-Y.NYB","^TNX","NQ=F","ES=F","^IXIC"]:
    get("yahoo "+s,Y.format(s),{"interval":"1h","range":"5d"},ymeta)
get("coinbase BTC-USD","https://api.exchange.coinbase.com/products/BTC-USD/ticker",pick=lambda j:j.get("price"))
get("coinbase USDT-USD","https://api.exchange.coinbase.com/products/USDT-USD/ticker",pick=lambda j:j.get("price"))
get("coinbase BTC-USD 1h candles","https://api.exchange.coinbase.com/products/BTC-USD/candles",{"granularity":3600},pick=lambda j:len(j))
get("okx spot BTC-USDT","https://www.okx.com/api/v5/market/ticker",{"instId":"BTC-USDT"},pick=lambda j:j["data"][0]["last"])
get("okx candles BTC-USDT 1H","https://www.okx.com/api/v5/market/candles",{"instId":"BTC-USDT","bar":"1H","limit":"30"},pick=lambda j:len(j["data"]))
get("okx USDC-USDT","https://www.okx.com/api/v5/market/ticker",{"instId":"USDC-USDT"},pick=lambda j:j["data"][0]["last"])
get("binance vision BTCUSDT","https://data-api.binance.vision/api/v3/ticker/price",{"symbol":"BTCUSDT"},pick=lambda j:j)
get("binance api BTCUSDT","https://api.binance.com/api/v3/ticker/price",{"symbol":"BTCUSDT"},pick=lambda j:j)
get("binance fapi OI","https://fapi.binance.com/fapi/v1/openInterest",{"symbol":"BTCUSDT"},pick=lambda j:j)
get("bybit tickers","https://api.bybit.com/v5/market/tickers",{"category":"linear","symbol":"BTCUSDT"},pick=lambda j:j["result"]["list"][0].get("openInterestValue"))
get("kraken USDT/USD","https://api.kraken.com/0/public/Ticker",{"pair":"USDTZUSD"},pick=lambda j:list(j["result"].values())[0]["c"])
