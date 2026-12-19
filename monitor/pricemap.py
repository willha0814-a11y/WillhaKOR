"""가격 지도 그림(PNG): 4H 캔들 + 위·아래 장애물 3개씩(강도별 색) + 현재가 + 4H 추세선 + 보유 포지션 선.

분석 리포트 '3. 가격 지도'를 모바일에서 한눈에 보기 위한 그림. 값은 output/summary.json·bars_4h.json·bars_1h.json을
그대로 쓴다(다시 계산하지 않음). 인터넷 불필요, matplotlib 필요(모니터 GitHub Actions에서는 쓰지 않음).

사용: python -m monitor.pricemap OUT.png [--pos '{"side":"롱","entry":44165,"sl":45950,"tp":48100,"label":"재량 롱"}']
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
H4 = 4 * 3600
GRADE_ALPHA = {"강": 0.55, "중": 0.32, "약": 0.16}


def k(p):
    return f"{p / 1000:.2f}".rstrip("0").rstrip(".") + "k"


def grade_of(price, obstacles, atr):
    best = None
    for o in obstacles or []:
        d = abs(o["price"] - price)
        if d <= 0.3 * atr and (best is None or d < best[0]):
            best = (d, o)
    return (best[1]["grade"], best[1]["score"]) if best else (None, None)


def overlaps(lv, s, atr, trend_now):
    """레벨 0.3×ATR 안에 있는 겹침 요소(최대 2개)."""
    lo, hi, px, tags = lv["low"], lv["high"], s["price"], []
    near = lambda x: x is not None and lo - 0.3 * atr <= x <= hi + 0.3 * atr   # noqa: E731
    if lo <= px <= hi:
        tags.append("현재가 포함")
    r = round(lv["price"] / 1000) * 1000
    if near(r):
        tags.append(f"라운드 {r // 1000}k")
    for name, v in trend_now:
        if near(v):
            tags.append(f"4H {name}선")
    rg = s.get("range_24h") or [None, None]
    if near(rg[1]):
        tags.append("24h 고점")
    if near(rg[0]):
        tags.append("24h 저점")
    for f in ((s.get("structure") or {}).get("fib") or {}).get("levels", []):
        if near(f["price"]):
            tags.append(f"피보 {f['ratio']}")
    opt = s.get("options") or {}
    for side, key in (("풋", "puts"), ("콜", "calls")):
        for w in opt.get(key, []):
            if near(w["strike"]):
                tags.append(f"{side} {w['strike'] // 1000}k 벽")
    return tags[:2]


def current_bar(bars4, bars1):
    """마지막 마감 4H 뒤의 1H 봉으로 진행 중 4H 봉을 만든다."""
    if not bars4:
        return None
    t0 = bars4[-1]["t"] + H4
    hs = [b for b in bars1 or [] if t0 <= b["t"] < t0 + H4]
    if not hs:
        return None
    return {"t": t0, "o": hs[0]["o"], "h": max(b["h"] for b in hs), "l": min(b["l"] for b in hs), "c": hs[-1]["c"], "live": True}


def with_price(bar, px):
    """진행 중 봉에 요약 현재가를 반영(1H 파일보다 최신)."""
    if bar and px:
        bar = dict(bar, c=px, h=max(bar["h"], px), l=min(bar["l"], px))
    return bar


def build(s, bars4, bars1, pos=None, n=30):
    """그림에 필요한 값만 모은다(테스트용으로 분리)."""
    atr, px = s["atr4"], s["price"]
    bars = bars4[-n:]
    cur = with_price(current_bar(bars4, bars1), px)
    if cur:
        bars = bars + [cur]
    st = s.get("structure") or {}
    trends = []
    for tl in st.get("trend_4h") or []:
        if str(tl.get("status", "")).startswith("유효") or "돌파" not in str(tl.get("status", "")):
            trends.append({"name": tl["kind"], "a": tl["a"], "b": tl["b"], "slope": tl["slope_per_4h"], "now": tl["now"]})
    trend_now = [(t["name"], t["now"]) for t in trends]
    bands = []
    for side, lvls, obs in (("위", s.get("levels_above") or [], st.get("obstacles_above")),
                            ("아래", s.get("levels_below") or [], st.get("obstacles_below"))):
        for i, lv in enumerate(lvls[:3]):
            g, sc = grade_of(lv["price"], obs, atr)
            bands.append({"side": side, "rank": i + 1, "low": lv["low"], "high": lv["high"], "price": lv["price"],
                          "grade": g, "score": sc, "dist": (lv["price"] - px) / atr, "touches": lv.get("touches"),
                          "tags": overlaps(lv, s, atr, trend_now)})
    return {"price": px, "atr": atr, "bars": bars, "bands": bands, "trends": trends, "pos": pos,
            "title": f"BTC 가격 지도 · {s.get('generated_et', '')} ET · 4H ATR {atr:,.0f}"}


def render(d, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ("Noto Sans CJK KR", "Noto Sans CJK JP", "Noto Sans CJK SC"):
        if any(f in x.name for x in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = f
            break
    plt.rcParams["axes.unicode_minus"] = False
    bars, px, atr = d["bars"], d["price"], d["atr"]
    t0 = bars[0]["t"]
    xs = lambda t: (t - t0) / H4   # noqa: E731
    fig, ax = plt.subplots(figsize=(7.2, 8.6), dpi=150)
    fig.subplots_adjust(left=0.1, right=0.6, top=0.94, bottom=0.05)
    ys = [b["l"] for b in bars] + [b["h"] for b in bars] + [x["low"] for x in d["bands"]] + [x["high"] for x in d["bands"]]
    if d.get("pos"):
        ys += [v for v in (d["pos"].get("sl"), d["pos"].get("tp"), d["pos"].get("entry")) if v]
    ylo, yhi = min(ys) - 0.4 * atr, max(ys) + 0.4 * atr
    nx = len(bars)
    # 장애물 띠
    for b in d["bands"]:
        col = "#d1495b" if b["side"] == "위" else "#2a9d8f"
        lo, hi = b["low"], b["high"]
        if hi - lo < 0.06 * atr:   # 단일 가격은 최소 두께로
            mid = (lo + hi) / 2
            lo, hi = mid - 0.03 * atr, mid + 0.03 * atr
        ax.axhspan(lo, hi, color=col, alpha=GRADE_ALPHA.get(b["grade"], 0.12), lw=0, zorder=1)
        g = f"{b['grade']}{b['score']}" if b["grade"] else "—"
        rng = k(b["low"]) if b["high"] - b["low"] < 1 else f"{k(b['low'])}~{k(b['high'])}"
        txt = f"{b['side']}{'①②③'[b['rank'] - 1]} {rng}  {g}  {b['dist']:+.1f} ATR"
        if b["tags"]:
            txt += "\n   " + " · ".join(b["tags"])
        ax.annotate(txt, xy=(1.0, b["price"]), xycoords=("axes fraction", "data"), xytext=(8, 0), textcoords="offset points",
                    va="center", fontsize=8.5, color=col, fontweight="bold" if b["grade"] == "강" else "normal",
                    annotation_clip=False)
    # 캔들
    for i, b in enumerate(bars):
        up = b["c"] >= b["o"]
        col = "#26a69a" if up else "#ef5350"
        ax.vlines(i, b["l"], b["h"], color=col, lw=0.9, zorder=3)
        ax.add_patch(plt.Rectangle((i - 0.32, min(b["o"], b["c"])), 0.64, max(abs(b["c"] - b["o"]), atr * 0.01),
                                   facecolor=col if not b.get("live") else "white", edgecolor=col, lw=0.9, zorder=4))
    # 4H 추세선
    for tl in d["trends"]:
        xa, xb = xs(tl["a"]["t"]), xs(tl["b"]["t"])
        x1 = max(min(xa, xb), -0.5)
        x2 = nx + 1.5
        y = lambda x: tl["b"]["price"] + tl["slope"] * (x - xb)   # noqa: E731
        ax.plot([x1, x2], [y(x1), y(x2)], ls="--", lw=1.1, color="#555", zorder=2)
        xl = nx - 7
        ax.text(xl, y(xl), f"4H {tl['name']}선 {k(tl['now'])}", fontsize=7.5, color="#444", va="bottom", ha="center",
                rotation=0, zorder=6, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))
    # 현재가
    ax.axhline(px, color="#1f4fd1", lw=1.6, zorder=5)
    ax.text(-0.4, px, f"현재 {px:,.0f}", color="white", fontsize=9, fontweight="bold", va="center", zorder=6,
            bbox=dict(boxstyle="round,pad=0.25", fc="#1f4fd1", ec="none"))
    # 보유 포지션
    p = d.get("pos") or {}
    same = p.get("entry") and p.get("sl") and abs(p["entry"] - p["sl"]) < 0.1 * atr
    for key, col, name in (("entry", "#777", "진입"), ("sl", "#f08c00", "SL"), ("tp", "#7b2cbf", "TP")):
        if not p.get(key) or (same and key == "entry"):
            continue
        if same and key == "sl":
            name = "진입·SL(본전)"
        ax.axhline(p[key], color=col, lw=1.3, ls=":", zorder=5)
        ax.text(1, p[key], f"{p.get('label', '보유')} {name} {p[key]:,.0f}", fontsize=8, color=col, va="bottom", zorder=7,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85))
    ax.set_ylim(ylo, yhi)
    ax.set_xlim(-1, nx + 1.5)
    ticks = [i for i, b in enumerate(bars) if datetime.fromtimestamp(b["t"], ET).hour == 23] or [0]
    ax.set_xticks(ticks)
    ax.set_xticklabels([datetime.fromtimestamp(bars[i]["t"] + 3600, ET).strftime("%m/%d") for i in ticks], fontsize=8)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1000:.1f}k"))
    ax.tick_params(axis="y", labelsize=8)
    ax.grid(axis="y", alpha=0.2)
    ax.set_title(d["title"], fontsize=10.5, loc="left")
    fig.text(0.1, 0.012, "띠 진하기 = 강도(12점: 강 8+ · 중 4~7 · 약 3 이하) · 빨강 위 저항 / 초록 아래 지지 · 흰 봉 = 진행 중",
             fontsize=7.5, color="#444")
    fig.savefig(out)
    plt.close(fig)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--pos", help='보유·계획 포지션 JSON {"side","entry","sl","tp","label"}')
    ap.add_argument("--bars", type=int, default=30)
    ap.add_argument("--simple", action="store_true", help="단순형(종가 선·라벨 1줄, 초안)")
    a = ap.parse_args(argv)
    s = json.loads((ROOT / "output/summary.json").read_text(encoding="utf-8"))
    b4 = json.loads((ROOT / "output/bars_4h.json").read_text(encoding="utf-8"))
    b1p = ROOT / "output/bars_1h.json"
    b1 = json.loads(b1p.read_text(encoding="utf-8")) if b1p.exists() else []
    d = build(s, b4, b1, json.loads(a.pos) if a.pos else None, a.bars)
    print((render_simple if a.simple else render)(d, a.out))


if __name__ == "__main__":
    sys.exit(main())


def render_simple(d, out):
    """단순형 초안: 4H 종가 선 하나 + 장애물 띠(라벨 1줄) + 현재가 + 보유 SL·TP."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ("Noto Sans CJK KR", "Noto Sans CJK JP"):
        if any(f in x.name for x in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = f
            break
    bars, px, atr = d["bars"], d["price"], d["atr"]
    fig, ax = plt.subplots(figsize=(6.4, 6.4), dpi=150)
    fig.subplots_adjust(left=0.04, right=0.62, top=0.92, bottom=0.04)
    p = d.get("pos") or {}
    ys = [b["c"] for b in bars] + [x["low"] for x in d["bands"]] + [x["high"] for x in d["bands"]] \
        + [v for v in (p.get("sl"), p.get("tp")) if v]
    ax.set_ylim(min(ys) - 0.3 * atr, max(ys) + 0.3 * atr)
    nx = len(bars)
    ax.set_xlim(-0.5, nx - 0.5)
    for b in d["bands"]:
        col = "#d1495b" if b["side"] == "위" else "#2a9d8f"
        lo, hi = b["low"], b["high"]
        if hi - lo < 0.08 * atr:
            lo, hi = b["price"] - 0.04 * atr, b["price"] + 0.04 * atr
        strong = b["grade"] == "강"
        ax.axhspan(lo, hi, color=col, alpha=0.5 if strong else 0.2, lw=0)
        g = f"{b['grade']}{b['score']}" if b["grade"] else ""
        ax.annotate(f"{k(b['price'])}  {g}  {b['dist']:+.1f}", xy=(1.0, b["price"]), xycoords=("axes fraction", "data"),
                    xytext=(8, 0), textcoords="offset points", va="center", fontsize=11, color=col,
                    fontweight="bold" if strong else "normal", annotation_clip=False)
    ax.plot(range(nx), [b["c"] for b in bars], color="#333", lw=1.8)
    ax.axhline(px, color="#1f4fd1", lw=2)
    ax.text(0.2, px, f"현재 {px:,.0f}", va="center", fontsize=12, fontweight="bold", color="white", zorder=6,
            bbox=dict(boxstyle="round,pad=0.3", fc="#1f4fd1", ec="none"))
    for key, col, name in (("sl", "#f08c00", "SL"), ("tp", "#7b2cbf", "TP")):
        if p.get(key):
            ax.axhline(p[key], color=col, lw=1.5, ls="--")
            ax.text(0.2, p[key], f"{name} {p[key]:,.0f}", fontsize=10, color=col, va="bottom", fontweight="bold")
    for s in ("top", "right", "left", "bottom"):
        ax.spines[s].set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(f"BTC 가격 지도 · {d['title'].split('·')[1].strip()}   (숫자 = 강도 · 거리 ATR)", fontsize=11, loc="left")
    fig.savefig(out)
    plt.close(fig)
    return out
