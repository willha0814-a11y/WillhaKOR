import requests
UA={"User-Agent":"Mozilla/5.0 (probe/1.0)"}
def get(name,url,params=None,pick=None):
    try:
        r=requests.get(url,params=params,headers=UA,timeout=25); s=r.status_code
        try: j=r.json()
        except Exception: j=r.text[:150]
        print(f"OK {s} {name}: {pick(j) if (pick and s==200) else str(j)[:150]}")
    except Exception as e: print(f"ERR {name}: {str(e)[:150]}")
def cg_ex(j):
    return [(x["name"],x.get("open_interest_btc")) for x in j[:12]]
get("coingecko deriv exchanges","https://api.coingecko.com/api/v3/derivatives/exchanges",{"order":"open_interest_btc_desc","per_page":15},cg_ex)
def cg_t(j):
    b=[x for x in j if x.get("index_id")=="BTC" and x.get("contract_type")=="perpetual"]
    tot=sum(x.get("open_interest") or 0 for x in b)
    top=sorted(b,key=lambda x:-(x.get("open_interest") or 0))[:8]
    return {"n":len(b),"total_usd":round(tot/1e9,2),"top":[(x["market"],x["symbol"],round((x.get("open_interest") or 0)/1e9,2),x.get("funding_rate")) for x in top]}
get("coingecko deriv tickers","https://api.coingecko.com/api/v3/derivatives",None,cg_t)
get("kraken futures","https://futures.kraken.com/derivatives/api/v3/tickers",None,lambda j:[(t["symbol"],t.get("openInterest")) for t in j["tickers"] if t["symbol"]=="PF_XBTUSD"])
get("hyperliquid","https://api.hyperliquid.xyz/info",None,lambda j:j)
try:
    r=requests.post("https://api.hyperliquid.xyz/info",json={"type":"metaAndAssetCtxs"},timeout=25)
    j=r.json(); i=[a["name"] for a in j[0]["universe"]].index("BTC"); print("OK",r.status_code,"hyperliquid BTC OI(coins)",j[1][i]["openInterest"],j[1][i]["funding"])
except Exception as e: print("ERR hyperliquid post",e)
get("bitmex","https://www.bitmex.com/api/v1/instrument",{"symbol":"XBTUSD","columns":"openInterest,openValue"},lambda j:j[0].get("openInterest"))
get("bitget","https://api.bitget.com/api/v2/mix/market/open-interest",{"symbol":"BTCUSDT","productType":"usdt-futures"},lambda j:j["data"])
get("gate","https://api.gateio.ws/api/v4/futures/usdt/contracts/BTC_USDT",None,lambda j:(j.get("position_size"),j.get("quanto_multiplier")))
get("coinalyze(키 없이)","https://api.coinalyze.net/v1/exchanges",None,lambda j:str(j)[:100])
get("coinglass(키 없이)","https://open-api-v4.coinglass.com/api/futures/open-interest/aggregated-history",{"symbol":"BTC","interval":"4h"},lambda j:str(j)[:100])
get("okx OI","https://www.okx.com/api/v5/public/open-interest",{"instType":"SWAP","instId":"BTC-USDT-SWAP"},lambda j:j["data"][0]["oiCcy"])
get("binance vision futures?","https://data-api.binance.vision/fapi/v1/openInterest",{"symbol":"BTCUSDT"},lambda j:j)
