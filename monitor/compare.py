"""대회 진입 vs 메인 스윙 규칙 비교 (2026-12-10 사용자 지시, 외부 호출 없음).

실행: python -m monitor.compare  → output/compare.md
- 대회 기록(data/contest_trades.csv 체결분 + data/contest_shadow.csv 체결분)의 각 진입을
  그 시각까지의 Coinbase 4H 봉으로 메인 규칙에 넣어 본다: 추세(일봉 MA50·200, 현재 요약 값 근사) ·
  장애물(진입가에서 목표 방향 1.5×ATR 안, 터치 2회 이상 또는 라운드 레벨) · 메인식 SL·TP1·TP2.
- 결과: 대회 실제 손익(R·$)과, 같은 자리를 메인 규칙(SL·TP)으로 잡았을 때의 첫 도달(1H 봉).
- 대회 가격은 CME 선물이라 현물로 바꿀 때 output/contest.json 베이시스를 뺀다(근사).
판정·매매안이 아니라 '필터가 무엇을 막았나'를 보는 기록이다.
"""
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import indicators as ind
from . import structure as stc

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data", ROOT / "output"
POINT_VALUE = 0.10
OBST_ATR = 1.5


def ts(s):
    s = (s or "").strip()[:16]
    try:
        return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp())
    except ValueError:
        return None


def et(t):
    return datetime.fromtimestamp(t, ET).strftime("%m/%d %H:%M")


def entries(trades, shadows, state):
    """비교 대상: 대회 실제 체결 + 섀도 체결(가격 도달). 반환 dict 목록."""
    out = []
    op = (state or {}).get("open_position") or {}
    for r in trades:
        if not r.get("status", "").startswith("체결"):
            continue
        try:
            e, sl, qty = float(r["price"]), float(r["sl"]), float(r["qty"])
        except (TypeError, ValueError):
            continue
        sg = 1 if r["side"] == "롱" else -1
        risk = abs(e - sl) * qty * POINT_VALUE
        pnl, note = None, ""
        if r.get("pnl_usd"):
            pnl = float(r["pnl_usd"])
        elif op.get("id") == r["id"] and state.get("equity") is not None:
            # 단일 보유 거래: 평가금 − 시작 자금 = 실현 + 미실현(다른 거래 손익은 csv pnl로 뺀다)
            other = sum(float(x["pnl_usd"]) for x in trades if x.get("pnl_usd") and x["id"] != r["id"])
            pnl = float(state["equity"]) - float(state["start_equity"]) - other
            note = "보유 중 평가"
        out.append({"id": r["id"], "kind": "대회 실제", "t": ts(r["order_et"]), "side": r["side"], "entry": e,
                    "sl": sl, "tp": float(r["tp"]) if r.get("tp") else None, "risk_usd": risk,
                    "pnl_usd": pnl, "R": None if pnl is None or not risk else pnl / risk, "note": note, "sg": sg})
    for r in shadows:
        if not r.get("fill_et"):
            continue
        e, sl = float(r["entry"]), float(r["sl"])
        out.append({"id": r["id"], "kind": "대회 섀도", "t": ts(r["created_et"]), "side": r["side"], "entry": e,
                    "sl": sl, "tp": float(r["tp2"]) if r.get("tp2") else None,
                    "risk_usd": abs(e - sl) * float(r.get("qty") or 1) * POINT_VALUE,
                    "pnl_usd": float(r["pnl_usd"]) if r.get("pnl_usd") else None,
                    "R": float(r["r"]) if r.get("r") else None, "note": r.get("status", ""),
                    "sg": 1 if r["side"] == "롱" else -1})
    return out


def main_rule(entry_spot, sg, t, bars4, daily):
    """그 시각까지 마감된 4H 봉으로 메인 규칙 점검. 반환: 판정·장애물·메인식 SL/TP."""
    done = [dict(b, done=True) for b in bars4 if b["t"] + 14400 <= t]
    if len(done) < 30:
        return {"ok": False, "why": "4H 봉 부족"}
    atr = ind.atr(done, 14)
    above, below = ind.swing_levels(done, atr, entry_spot)
    fwd = below if sg < 0 else above                       # 목표 방향 레벨(가까운 순)
    back = above if sg < 0 else below
    strong = [l for l in fwd if l["touches"] >= 2 or l["round"]]
    obst = [l for l in strong if abs(l["price"] - entry_spot) <= OBST_ATR * atr]
    fails = []
    ma50, ma200 = (daily or {}).get("ma50"), (daily or {}).get("ma200")
    if ma50 and ma200 and ((sg > 0 and entry_spot < ma50 and entry_spot < ma200) or
                           (sg < 0 and entry_spot > ma50 and entry_spot > ma200)):
        fails.append("역추세")
    if obst:
        fails.append("장애물 " + "·".join(f"{l['price'] / 1000:.1f}k({l['touches']}회)" for l in obst[:2]))
    # 메인식 SL: 진입 레벨(뒤쪽 가장 가까운 레벨 또는 진입가) 바깥 + 0.5ATR, 최소 1ATR·1%
    ref = entry_spot
    near_back = [l for l in back if abs(l["price"] - entry_spot) <= 0.5 * atr]
    if near_back:
        ref = near_back[0]["high"] if sg < 0 else near_back[0]["low"]
    sl = ref + 0.5 * atr if sg < 0 else ref - 0.5 * atr
    min_d = max(atr, entry_spot * 0.01)
    sl = max(sl, entry_spot + min_d) if sg < 0 else min(sl, entry_spot - min_d)
    tp1_min = max(1.5 * atr, entry_spot * 0.02)
    tgts = [l["price"] for l in fwd]
    tp1 = next((p for p in tgts if abs(p - entry_spot) >= tp1_min), None)
    tp2 = next((p for p in tgts if tp1 and abs(p - entry_spot) >= abs(tp1 - entry_spot) + atr), None)
    return {"ok": True, "atr": atr, "fails": fails, "pass": not fails, "sl": round(sl), "tp1": tp1, "tp2": tp2}


def outcome(e, sg, sl, tp1, tp2, t, bars1h, atr):
    if tp1 is None:
        return "TP 구조 없음", None
    rows = [{"id": 0, "side": "롱" if sg > 0 else "숏", "entry": e, "sl": sl, "tp1": tp1, "tp2": tp2,
             "since": t, "atr": atr}]
    v = stc.verify_rows(rows, bars1h, atr)[0]
    if v["status"] == "진입가 미도달":
        return "미도달", None
    risk = abs(e - sl)
    last = bars1h[-1]["c"]
    first = v.get("first")
    if first == "sl":
        return "SL", -1.0
    if first in ("tp1", "tp2"):
        r1 = abs(tp1 - e) / risk
        if "tp2" in v["events"]:
            return "TP2", round(0.3 * r1 + 0.7 * abs(tp2 - e) / risk, 2)
        if "sl" in v["events"]:
            return "TP1 후 SL", round(0.3 * r1 - 0.7 * 1.0, 2)
        return "TP1 후 보유", round(0.3 * r1 + 0.7 * sg * (last - e) / risk, 2)
    return "보유(평가)", round(sg * (last - e) / risk, 2)


def build(data_dir=DATA, out_dir=OUT):
    trades = list(csv.DictReader((data_dir / "contest_trades.csv").open(encoding="utf-8")))
    shadows = list(csv.DictReader((data_dir / "contest_shadow.csv").open(encoding="utf-8")))
    state = yaml.safe_load((data_dir / "contest_state.yaml").read_text(encoding="utf-8")) or {}
    bars4 = json.loads((out_dir / "bars_4h.json").read_text(encoding="utf-8"))
    bars1h = json.loads((out_dir / "bars_1h.json").read_text(encoding="utf-8"))
    summ = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    try:
        basis = json.loads((out_dir / "contest.json").read_text(encoding="utf-8")).get("basis") or 0
    except FileNotFoundError:
        basis = 0
    rows = []
    for x in entries(trades, shadows, state):
        if not x["t"]:
            continue
        es = x["entry"] - basis
        m = main_rule(es, x["sg"], x["t"], bars4, summ.get("daily"))
        if not m["ok"]:
            rows.append({**x, "verdict": m["why"]})
            continue
        res, r = outcome(es, x["sg"], m["sl"], m["tp1"], m["tp2"], x["t"], bars1h, m["atr"])
        rows.append({**x, "entry_spot": round(es), "verdict": "통과" if m["pass"] else "제외: " + " / ".join(m["fails"]),
                     "main_sl": m["sl"], "main_tp1": m["tp1"], "main_tp2": m["tp2"], "main_res": res, "main_R": r,
                     "atr": round(m["atr"])})
    return rows, basis


def render(rows, basis):
    L = [f"# 대회 진입 vs 메인 규칙 ({datetime.now(ET).strftime('%m/%d %H:%M')} ET)", "",
         "| id | 구분 | 시각 | 방향 | 대회 진입 | 대회 결과 | 메인 판정 | 메인식 결과 |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        cres = "-" if r.get("R") is None else f"{r['R']:+.2f}R" + (f" (${r['pnl_usd']:+,.0f})" if r.get("pnl_usd") is not None else "")
        mres = r.get("main_res", "-") + ("" if r.get("main_R") is None else f" {r['main_R']:+.2f}R")
        L.append(f"| {r['id']} | {r['kind']} | {et(r['t'])} | {r['side']} | {r['entry']:,.0f} | {cres} | {r['verdict']} | {mres} |")
    L += ["", f"- 대회 가격(CME) → 현물 환산: 베이시스 {basis:+.0f} 차감(현재값 근사). 추세는 현재 일봉 MA50·200 근사",
          "- 메인식: SL = 진입 레벨 바깥 + 0.5×ATR(최소 1×ATR·1%), TP1 = 1.5×ATR·2% 이상 첫 레벨(30%), TP2 = TP1 + 1×ATR 이상 다음 레벨(70%)",
          "- 장애물 = 목표 방향 1.5×ATR 안의 터치 2회 이상 또는 라운드 레벨(근거 2개 근사). 판정 기록용, 매매안 아님"]
    return L


def main(argv):
    rows, basis = build()
    L = render(rows, basis)
    (OUT / "compare.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
