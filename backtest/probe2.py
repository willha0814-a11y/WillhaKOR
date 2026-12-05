import requests, json, os
UA={"User-Agent":"Mozilla/5.0 (btc-swing-monitor)"}
os.makedirs("backtest/data",exist_ok=True)
r=requests.get("https://farside.co.uk/btc/",headers=UA,timeout=30); open("backtest/data/farside_btc.html","w").write(r.text)
r=requests.get("https://farside.co.uk/bitcoin-etf-flow-all-data/",headers=UA,timeout=30); open("backtest/data/farside_all.html","w").write(r.text)
cm="https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
r=requests.get(cm,params={"assets":"btc","metrics":"FlowInExNtv,FlowOutExNtv,FlowInExUSD,FlowOutExUSD,SplyExNtv","frequency":"1d","start_time":"2026-11-20","page_size":50},headers=UA,timeout=30)
open("backtest/data/cm.json","w").write(r.text)
r=requests.get(cm,params={"assets":"btc","metrics":"FlowInExNtv,FlowOutExNtv","frequency":"1d","start_time":"2023-01-01","page_size":10000},headers=UA,timeout=60)
open("backtest/data/cm_hist.json","w").write(r.text)
r=requests.get("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio",params={"ccy":"BTC","period":"1D"},headers=UA,timeout=30)
open("backtest/data/okx_ls.json","w").write(r.text)
