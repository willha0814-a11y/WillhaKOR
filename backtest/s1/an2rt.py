import json, statistics as st
from datetime import datetime, timezone
from collections import Counter
r=json.load(open("result_s2rt.json"))
OOS=int(datetime(2025,12,1,tzinfo=timezone.utc).timestamp())
def s(tr):
    if not tr: return "0건"
    R=[t["R"] for t in tr]; eq=pk=dd=0; ls=cur=0
    for x in R:
        eq+=x; pk=max(pk,eq); dd=min(dd,eq-pk); cur=cur+1 if x<0 else 0; ls=max(ls,cur)
    se=st.pstdev(R)/len(R)**.5
    return f"n={len(R)} 승률 {sum(x>0 for x in R)/len(R)*100:.0f}% 평균 {st.mean(R):+.3f}R(±{se:.3f}) 합 {sum(R):+.1f}R DD {dd:.1f}R 연패 {ls}"
for f,T in r["main"].items():
    print(f"\n== 본안 수수료 {f}"); print(" 전체", s(T)); print(" IS ", s([t for t in T if t["t"]<OOS])); print(" OOS", s([t for t in T if t["t"]>=OOS]))
    for sd,n in ((1,"롱"),(-1,"숏")): print(" ",n, s([t for t in T if t["side"]==sd]))
    for y in range(2023,2027): print(" ",y, s([t for t in T if datetime.fromtimestamp(t["t"],timezone.utc).year==y]))
    print("  청산", Counter(t["why"] for t in T), "평균 SL%", round(st.mean(t["slp"] for t in T),2))
print("\n== 민감도 (IS 평균R / OOS 평균R / 전체 n)")
pos=0;tot=0
for k,T in r["grid"].items():
    a=[t["R"] for t in T if t["t"]<OOS]; b=[t["R"] for t in T if t["t"]>=OOS]
    m=st.mean([t["R"] for t in T]); tot+=1; pos+= m>0
    print(f" {k:16s} IS {st.mean(a):+.3f} OOS {st.mean(b) if b else 0:+.3f} 전체 {m:+.3f} n={len(T)}")
print("전체 평균 플러스 조합", pos, "/", tot)
