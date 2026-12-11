"""진입 장애물(H3·S4 실전 경로) 점검 — 결과 보기 전 정한 4개 질문.
O1 포지션 1개로 막힌 신호의 단독 성과 / O2 슬롯 2개(H3·S4 각 1, 같은 방향만 겹침 허용) / O3 H3 밤 신호 지연·추격 한계 / O4 S4 진입 시각 11시 vs 신호 확인 즉시"""
import sys; sys.path.insert(0, "/home/claude/bt/backtest/explore_1211")
import core
from core import *
core.FEE = 0.0001
c = load(); c, b4 = build(c); sim = Sim(c, b4)
END = int(sim.T[-1])
h3 = gen_trades(sim, c, b4, "H3"); s4 = gen_trades(sim, c, b4, "S4")
W = {"H3": 2.0, "S4": 1.0}
def seg(trs, w=W, label=""):
    out = []
    for lab, a, b in [("설계", DES0, DES1), ("확인", DES1, 10**12)]:
        sub = sorted([t for t in trs if a <= t["sig_t"] < b and not t["open"]], key=lambda t: t["exit_t"])
        x = np.array([t["R"] * w[t["strat"]] for t in sub]); yrs = (min(b, END) - a) / 86400 / 365.25
        cum = np.cumsum(x) if len(x) else np.zeros(1); dd = (cum - np.maximum.accumulate(np.r_[0, cum])[1:]).min()
        out.append(f"{lab} n{len(x):3d} 연{x.sum()/yrs:+6.1f}% DD{dd:6.1f}%")
    print(f"{label:34s}| " + " | ".join(out))
def rs(trs, label):
    for lab, a, b in [("설계", DES0, DES1), ("확인", DES1, 10**12)]:
        R = [t["R"] for t in trs if a <= t["sig_t"] < b and not t["open"]]
        st = stats(R, 1)
        print(f"  {label:30s} {lab} n{st.get('n',0):3d} " + (f"평균 {st['mean']:+.2f}R [{st['lo']:+.2f},{st['hi']:+.2f}] 승률 {st['win']:.0%}" if st.get('n') else ""))
prio = {"H3": 0, "S4": 1}
A = one_pos(h3 + s4, prio)
print("== 기준선 A (포지션 1개, H3>S4)"); seg(A, label="A 현행")
# O1
taken = {(t["strat"], t["entry_t"]) for t in A}
blocked = [t for t in h3 + s4 if (t["strat"], t["entry_t"]) not in taken and t["sig_t"] >= DES0]
def held_side(t):
    for u in A:
        if u["entry_t"] <= t["entry_t"] < u["exit_t"]: return u
    return None
print("\n== O1 포지션 1개 때문에 못 들어간 신호(단독으로 들어갔다면)")
for st_ in ("H3", "S4"):
    for rel in ("같은 방향", "반대 방향"):
        sel = [t for t in blocked if t["strat"] == st_ and held_side(t) and ((held_side(t)["side"] == t["side"]) == (rel == "같은 방향"))]
        rs(sel, f"{st_} 막힘·보유와 {rel}")
# O2 슬롯 2개: 전략별 1포지션, 같은 방향일 때만 겹침 허용(로빈후드 한 방향 상계), 반대면 낮은 순위 건너뜀
def two_slot(h3, s4, allow_opp=False):
    H = one_pos(h3); out = list(H)
    busy = -1
    for t in sorted(s4, key=lambda x: x["entry_t"]):
        if t["entry_t"] < busy: continue
        h = next((u for u in H if u["entry_t"] <= t["entry_t"] < u["exit_t"]), None)
        if h and h["side"] != t["side"] and not allow_opp: continue
        out.append(t); busy = t["exit_t"]
    return out
print("\n== O2 슬롯 2개(H3·S4 동시 보유, 같은 방향만)")
seg(two_slot(h3, s4), label="B1 H3 2%+S4 1% 동시(총위험 3%)")
seg(two_slot(h3, s4), w={"H3": 1.34, "S4": 0.66}, label="B2 동시·총위험 2% 유지(비례 축소)")
seg(two_slot(h3, s4, True), label="B3 반대 방향도(별도 계정 가정)")
# O3 H3 실행 지연·추격 한계
print("\n== O3 H3 실제 진입 시각 반영")
def h3_exec(chase=1.0, night_enter=True, day_delay=1):
    out = []
    TC, ATR, Cc = b4.tc.values, b4.atr.values, b4.c.values
    for sd in (1, -1):
        for i in brk_signals(b4, 120, sd):
            if not ma_ok(b4, i, sd): continue
            tc = int(TC[i]); hr = pd.Timestamp(tc, unit="s", tz="UTC").tz_convert(ET).hour
            night = hr >= 23 or hr < 8
            if night:
                if not night_enter: continue
                d = pd.Timestamp(tc, unit="s", tz="UTC").tz_convert(ET)
                d9 = (d + pd.Timedelta(days=1 if d.hour >= 23 else 0)).replace(hour=9, minute=0, second=0)
                te = int(d9.tz_convert("UTC").timestamp())
            else:
                te = tc + 3600 * day_delay
            j = int(np.searchsorted(sim.T, te))
            if j >= len(sim.T): continue
            mv = (sim.O[j] - Cc[i]) * sd / ATR[i]
            r = sim.run(j, sd, 2.0, ATR[i])
            if r is None: continue
            out.append(dict(strat="H3", sig_t=tc, entry_t=int(sim.T[j]), side=sd, night=night, mv=mv, **r))
    return sorted(out, key=lambda x: x["entry_t"])
ex = h3_exec()
rs([t for t in ex if t["mv"] <= 1.0], "추격 한계 안(진입)")
rs([t for t in ex if t["mv"] > 1.0], "추격 한계 밖(현행 섀도)")
rs([t for t in ex if t["night"]], "밤 신호 09시 진입")
for ch in (0.5, 1.0, 1.5, 99):
    sel = [t for t in ex if t["mv"] <= ch]
    seg(one_pos(sel + s4, prio), label=f"A' 실행지연·추격 {ch}ATR")
# O4 S4 진입 시각
print("\n== O4 S4 진입 시각(거래일 다음 날 ET h시)")
for hr in (9, 11, 14):
    s = gen_trades(sim, c, b4, "S4", hour=hr); rs(s, f"S4 {hr}시")
