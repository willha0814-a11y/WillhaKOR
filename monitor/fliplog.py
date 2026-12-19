"""판단 전환(combo) 알림 채점: 발동 뒤 24h·72h 가격이 예상 방향으로 갔는지.

- 발동 기록: 모니터가 data/state.json "flip_hits"에 남김(id, t, price, atr, dir: flip-up=+1 / flip-dn=-1, vals)
- 채점: 분석이 `python -m monitor.fliplog score [--json]` 실행 → data/flip_scores.json에 누적(한 번 채점한 건은 유지)
  r24·r72 = (그 시각 1H 종가 − 발동가) ÷ ATR × dir(+면 예상 방향), mfe·mae = 72h 안 예상 방향 최대 이동·반대 최대 이동(ATR)
  적중 = r72 > 0. 1H 봉은 output/bars_1h.json(약 22일)만 쓴다.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
H = 3600


def score_hit(h, bars, now_s):
    if not h.get("dir") or not h.get("atr") or not h.get("price") or now_s < h["t"] + 72 * H:
        return None
    t0, p0, a, d = h["t"], h["price"], h["atr"], h["dir"]
    win = [b for b in bars if t0 <= b["t"] and b["t"] + H <= t0 + 72 * H]
    if not win or win[-1]["t"] + H < t0 + 72 * H - H:
        return None

    def close_at(hrs):
        c = [b for b in win if b["t"] + H <= t0 + hrs * H]
        return c[-1]["c"] if c else None
    c24, c72 = close_at(24), close_at(72)
    if c24 is None or c72 is None:
        return None
    hi, lo = max(b["h"] for b in win), min(b["l"] for b in win)
    fav, adv = ((hi - p0), (p0 - lo)) if d > 0 else ((p0 - lo), (hi - p0))
    r72 = (c72 - p0) / a * d
    return {"id": h["id"], "t": t0, "price": p0, "dir": d, "r24": round((c24 - p0) / a * d, 2), "r72": round(r72, 2),
            "mfe": round(fav / a, 2), "mae": round(adv / a, 2), "hit": r72 > 0}


def summarize(rows):
    n = len(rows)
    if not n:
        return {"n": 0}
    mean = lambda k: round(sum(r[k] for r in rows) / n, 2)   # noqa: E731
    return {"n": n, "hit_rate": round(sum(r["hit"] for r in rows) / n, 2), "r24": mean("r24"), "r72": mean("r72"),
            "mfe": mean("mfe"), "mae": mean("mae"),
            "by_dir": {k: sum(1 for r in rows if r["dir"] == v) for k, v in (("up", 1), ("dn", -1))}}


def run(state, bars, scores, now_s):
    done = {(s["id"], s["t"]) for s in scores}
    new = []
    for h in state.get("flip_hits") or []:
        if (h["id"], h["t"]) in done:
            continue
        r = score_hit(h, bars, now_s)
        if r:
            new.append(r)
    pending = [h for h in state.get("flip_hits") or [] if (h["id"], h["t"]) not in done and h not in new]
    return scores + new, new, len(pending) - 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["score"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    load = lambda p, d: json.loads(p.read_text(encoding="utf-8")) if p.exists() else d   # noqa: E731
    state = load(ROOT / "data/state.json", {})
    bars = load(ROOT / "output/bars_1h.json", [])
    sp = ROOT / "data/flip_scores.json"
    scores = load(sp, [])
    allr, new, _ = run(state, bars, scores, int(time.time()))
    if new:
        sp.write_text(json.dumps(allr, ensure_ascii=False, indent=1), encoding="utf-8")
    hits = state.get("flip_hits") or []
    out = {"fired": len(hits), "scored": len(allr), "new": new, "pending": len(hits) - len(allr), "summary": summarize(allr)}
    print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else
          f"판단 전환 발동 {out['fired']} · 채점 {out['scored']}(신규 {len(new)}) · 요약 {out['summary']}")


if __name__ == "__main__":
    sys.exit(main())
