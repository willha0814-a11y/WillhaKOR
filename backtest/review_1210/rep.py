import pickle, sys
sys.path.insert(0, "/tmp/review")
from core import *

c = load(); c, b4 = build(c); sim = Sim(c, b4)
END = int(c.t.max()) + 3600
YA = (DES1 - DES0) / 86400 / 365; YB = (END - DES1) / 86400 / 365
print(f"데이터 끝 {pd.Timestamp(END, unit='s')} · 설계 {YA:.2f}년 · 확인 {YB:.2f}년")


def split(tr):
    a = [t for t in tr if DES0 <= t["sig_t"] < DES1 and not t["open"]]
    b = [t for t in tr if t["sig_t"] >= DES1 and not t["open"]]
    return a, b


def line(name, tr, key="R"):
    a, b = split(tr)
    sa, sb = stats([t[key] for t in a], YA), stats([t[key] for t in b], YB)
    f = lambda s: (f"n{s['n']:3d} {s['mean']:+.2f}R [{s['lo']:+.2f},{s['hi']:+.2f}] 승{s['win']*100:3.0f}% DD{s['mdd']:+.1f}R 연패{s['streak']} 연{s['per_yr']:.0f}건" if s["n"] else "n0")
    nopen = sum(t["open"] for t in tr)
    print(f"{name:34s} | 설계 {f(sa)} | 확인 {f(sb)}" + (f" | 미결{nopen}" if nopen else ""))
    return sa, sb


ALL = {}
print("## 기준 구현 (모니터식: 현재 ATR 트레일, 진입 후 4H 종가 극값, 갭 반영 SL, 전략별 포지션 1개)")
for s in ["H3", "H3롱", "H3숏", "H3-S", "H3-S숏", "S4"]:
    tr = gen_trades(sim, c, b4, s); ALL[s] = tr; line(s, one_pos(tr))
print("## 펀딩 반영(Deribit, 참고)")
for s in ["H3", "H3-S", "H3-S숏", "S4"]: line(s + " 펀딩", one_pos(ALL[s]), "Rf")
print("## H3 MA200 역방향")
line("H3 역방향", one_pos(gen_trades(sim, c, b4, "H3", filt="anti")))
line("H3 필터없음", one_pos(gen_trades(sim, c, b4, "H3", filt="none")))
print("## 설계자 방식 재현(고정 진입 ATR, 극값에 진입가 포함, 갭 무시)")
DK = dict(fixed_atr=True, ext_from_entry=True, gap=False)
for s in ["H3", "H3롱", "H3숏", "H3-S", "H3-S숏", "S4"]:
    line(s + " 설계자식", one_pos(gen_trades(sim, c, b4, s, **dict(DK))))
print("## S4 민감도")
for thr in (200, 300, 500):
    for hr in (9, 11, 16):
        line(f"S4 thr{thr} {hr}시ET", one_pos(gen_trades(sim, c, b4, "S4", thr=thr, hour=hr)))
s4 = one_pos(ALL["S4"])
line("S4 롱만", [t for t in s4 if t["side"] > 0]); line("S4 숏만", [t for t in s4 if t["side"] < 0])
print("## H3-S 이웃 변형(SL·트레일)")
for k in (1.0, 1.5, 2.0):
    for m in (2.5, 3, 4):
        line(f"H3-S SL{k} T{m}", one_pos(gen_trades(sim, c, b4, "H3-S", k_sl=k, m=m)))
print("## 연도별 (기준)")
for s in ["H3", "H3-S", "H3-S숏", "S4"]:
    tr = [t for t in one_pos(ALL[s]) if not t["open"] and t["sig_t"] >= DES0]
    yrs = pd.Series([t["R"] for t in tr], index=pd.to_datetime([t["sig_t"] for t in tr], unit="s").year)
    print(s, " · ".join(f"{y}: n{len(g)} {g.mean():+.2f} ({g.sum():+.1f}R)" for y, g in yrs.groupby(level=0)))
pickle.dump(dict(ALL=ALL, END=END), open("/tmp/review/trades.pkl", "wb"))
