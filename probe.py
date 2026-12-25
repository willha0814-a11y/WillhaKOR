import time, tempfile
from monitor import flows, liquidity, main
n=int(time.time())
f=flows.collect(n)
for l in main.render_flows(f): print("@@",l)
with tempfile.TemporaryDirectory() as d: q=liquidity.collect(n,d)
for l in liquidity.render(q,None,None): print("@@",l)
