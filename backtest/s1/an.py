import json, statistics as st
from datetime import datetime, timezone
r = json.load(open("result.json"))
OOS = int(datetime(2025,12,1,tzinfo=timezone.utc).timestamp())
def summ(tr, lab):
    if not tr: print(f"{lab}: 0건"); return
    R=[t["R"] for t in tr]; w=sum(1 for x in R if x>0)
    eq=0;pk=0;dd=0;ls=0;cur=0
    for x in R:
        eq+=x;pk=max(pk,eq);dd=min(dd,eq-pk)
        cur=cur+1 if x<0 else 0; ls=max(ls,cur)
    se=st.pstdev(R)/len(R)**.5 if len(R)>1 else 0
    print(f"{lab}: n={len(tr)} 승률 {w/len(tr)*100:.0f}% 평균 {st.mean(R):+.3f}R (±{se:.3f}) 합계 {sum(R):+.1f}R 최대DD {dd:.1f}R 최대연패 {ls}")
first = min(t["t"] for t in r["s1"]["0.02"]); print("시작", datetime.fromtimestamp(first,timezone.utc).date())
for fee in ("0.02","0.1"):
    T=r["s1"][fee]; print(f"\n== S1 수수료 {fee}%")
    summ([t for t in T if t["t"]<OOS],"IS(~2025-11)"); summ([t for t in T if t["t"]>=OOS],"OOS(2025-12~)")
    for s in ("S1-A","S1-B"): summ([t for t in T if t["setup"]==s], s)
    for side,n in ((1,"롱"),(-1,"숏")): summ([t for t in T if t["side"]==side], n)
    for y in range(2023,2027): summ([t for t in T if datetime.fromtimestamp(t["t"],timezone.utc).year==y], str(y))
    from collections import Counter; print("청산 사유", Counter(t["why"] for t in T))
H=r["h3"]; print("\n== H3"); summ([t for t in H if t["t"]<OOS],"IS"); summ([t for t in H if t["t"]>=OOS],"OOS"); summ(H,"전체")
for y in range(2023,2027): summ([t for t in H if datetime.fromtimestamp(t["t"],timezone.utc).year==y], f"H3 {y}")
