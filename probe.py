import requests, json, time
def g(u, **k):
    t=time.time(); r=requests.get(u, timeout=40, headers={"User-Agent":"Mozilla/5.0 (btc-swing-monitor)"}, **k); print("@@==",u,r.status_code,len(r.content),round(time.time()-t,1)); return r
def run(f):
    try: f()
    except Exception as e: print("@@ERR",repr(e)[:300])
def st():
    d=g("https://stablecoins.llama.fi/stablecoincharts/all").json()
    for i in (-1,-2,-8,-31): print("@@",time.strftime("%F",time.gmtime(int(d[i]["date"]))),d[i]["totalCirculatingUSD"].get("peggedUSD"))
def cot():
    for q in ({"cftc_contract_market_code":"133741"},{"$where":"contract_market_name like '%BITCOIN%'"}):
        d=g("https://publicreporting.cftc.gov/resource/gpe5-46if.json",params={**q,"$order":"report_date_as_yyyy_mm_dd DESC","$limit":3}).json()
        for x in d: print("@@",{k:v for k,v in x.items() if any(s in k for s in("report_date","contract_market","open_interest_all","lev_money_pos","asset_mgr_pos","dealer_pos","change_in_lev","change_in_asset"))} if isinstance(x,dict) else x)
def hl():
    d=g("https://stats-data.hyperliquid.xyz/Mainnet/leaderboard").json(); r=d["leaderboardRows"]; print("@@",len(r),json.dumps(r[0])[:500])
    top=sorted(r,key=lambda x:-float(x["accountValue"]))[:40]; L=S=n=0; t=time.time()
    for x in top:
        p=requests.post("https://api.hyperliquid.xyz/info",json={"type":"clearinghouseState","user":x["ethAddress"]},timeout=20)
        if p.status_code!=200: print("@@hl",p.status_code); break
        for a in p.json()["assetPositions"]:
            q=a["position"]
            if q["coin"]=="BTC":
                n+=1; v=float(q["positionValue"]); 
                if float(q["szi"])>0: L+=v
                else: S+=v
    print("@@HL top40",n,round(L/1e6,1),round(S/1e6,1),round(time.time()-t,1),"s")
def opt():
    d=g("https://www.deribit.com/api/v2/public/get_book_summary_by_currency",params={"currency":"BTC","kind":"option"}).json()["result"]
    c=sum(x["open_interest"] for x in d if x["instrument_name"].endswith("C")); p=sum(x["open_interest"] for x in d if x["instrument_name"].endswith("P")); print("@@pc",round(c),round(p),round(p/c,2))
for f in (st,cot,hl,opt): run(f)
