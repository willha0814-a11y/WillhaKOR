import sys, time
sys.path.insert(0, ".")
from monitor import oi_agg as oa
import requests
px = float(requests.get("https://api.exchange.coinbase.com/products/BTC-USD/ticker", timeout=20).json()["price"])
d = requests.get("https://www.deribit.com/api/v2/public/ticker", params={"instrument_name": "BTC-PERPETUAL"}, timeout=20).json()["result"]
ex, err = oa.fetch_all(d["open_interest"], px)
print("RES price", px, "errors", err)
for k, v in ex.items(): print("RES", k, round(v["btc"]), v["funding"])
b, h = oa.build(ex, px, int(time.time()), [])
for line in oa.render(b): print("RES", line)
