import sys, numpy as np
exec(open(sys.argv[3] + "/deep3.py").read().split('print("## 실행 가능 시간')[0])
H3L, H3S_ = signals("brk", 1, 120), signals("brk", -1, 120); L7 = signals("brk", 1, 42)
awake = {7, 8, 11, 12, 15, 16, 19, 20, 23}
srcs = [("H3롱", H3L, 1, dict(k=2)), ("H3숏", H3S_, -1, dict(k=2)), ("H3-S", L7, 1, dict(hours=awake, delay=True))]
ev = []
for pri, (name, sigs, sd, kw) in enumerate(srcs): ev += [(i, pri, sd, kw) for i in sigs]
ev.sort(key=lambda x: (x[0], x[1])); R = []; busy = 0
for i, pri, sd, kw in ev:
    if TC[i] < busy: continue
    rr = bt([i], sd, **kw)
    if not rr: continue
    j = idx.get(TC[i]); r = run(j, sd, O[j] - sd*kw.get("k", 1.5)*ATR[i], atr=ATR[i])
    R.append(rr[0][1]); busy = r[1] if r else busy
R = np.array(R); n_yr = len(R) / ((h4.dt.iloc[-1] - START).days/365)
print(f"거래 {len(R)}건 · 연 {n_yr:.0f}건 · 평균 {R.mean():+.2f}R · 표준편차 {R.std():.2f}R · 승률 {np.mean(R>0)*100:.0f}%")
# 켈리: 성장률 최대 f (거래당 자본 대비 위험 비율)
fs = np.linspace(0.001, 0.2, 400); g = [np.mean(np.log1p(f*np.maximum(R, -0.99/f))) for f in fs]
print(f"전체 켈리 f* ≈ {fs[int(np.argmax(g))]*100:.1f}% (하프 {fs[int(np.argmax(g))]*50:.1f}%)")
# 할인: 실전 우위가 백테스트보다 0.2R 낮다고 가정
Rd = R - 0.2; g2 = [np.mean(np.log1p(f*np.maximum(Rd, -0.99/f))) for f in fs]
print(f"우위 −0.2R 할인 시 켈리 ≈ {fs[int(np.argmax(g2))]*100:.1f}%")
rng = np.random.default_rng(1); N = int(round(n_yr))
for lab, RR in (("백테스트", R), ("−0.2R 할인", Rd)):
    print(f"--- 1년 부트스트랩 ({lab}, 연 {N}건, 2만 회, 서킷 브레이커 없음)")
    for risk in (0.5, 1, 2, 3, 5, 8):
        sims = rng.choice(RR, (20000, N)); eq = np.cumprod(1 + risk/100*sims, axis=1)
        peak = np.maximum.accumulate(np.c_[np.ones(20000), eq], axis=1)[:, 1:]; mdd = (eq/peak - 1).min(axis=1)
        fin = eq[:, -1] - 1
        print(f"위험 {risk:>3}% | 수익 중앙 {np.median(fin)*100:+6.1f}% · 하위5% {np.percentile(fin,5)*100:+6.1f}% · 상위10% {np.percentile(fin,90)*100:+6.1f}% | 낙폭 중앙 {np.median(mdd)*100:5.1f}% · 낙폭30%+ {np.mean(mdd<-0.3)*100:4.1f}% · 50%+ {np.mean(mdd<-0.5)*100:4.1f}% | 수익/낙폭 {np.median(fin)/-np.median(mdd):.2f}")
