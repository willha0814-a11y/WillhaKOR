"""S4 ETF 모멘텀 섀도 원장(주간 점검용, 2026-12-11).

모니터 main 브랜치의 data/flows.json 커밋 이력(모니터가 그때 본 값)과 output/bars_1h.json으로
2026-12-11 이후 진입하는 모든 S4 신호를 백테스트와 같은 규칙으로 가상 체결한다. 매매 로직은 바꾸지 않는다.

규칙(backtest core.py·monitor/etf_signal.py와 같음): 거래일 D 합계 |x| ≥ 300($M) → D+1 ET 11시 시가 진입,
SL = 진입 ∓ 1.5×ATR(4H Wilder14, 진입 시점 마감 봉), 4H 마감마다 진입 후 최고(숏 최저) 4H 종가 ∓ 3×ATR(불리한 쪽 이동 금지),
SL 도달 시 갭 반영 + 슬리피지 0.1%, 14일 시간 청산, 수수료 0.01%/측. S4끼리 포지션 1개(보유 중 신호 건너뜀, 반대 전환 없음).
신호 판정은 '최신 값'(사후 수정 반영). '처음 본 값'과 판정이 다르면 부분 집계 차이로 표시.

사용: python3 s4_weekly.py --main /path/to/main-clone --ledger /path/to/ledger.csv [--since 2026-12-11] [--json]
main 클론은 `git fetch --shallow-since=2026-12-09 origin main`이 되어 있어야 한다.
"""
import argparse, csv, json, os, subprocess
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
H4 = 14400
FEE, SLIP, THR = 0.0001, 0.001, 300.0
FIELDS = ["date", "total_first", "total_last", "first_seen_et", "side", "status", "entry_et", "entry", "sl0",
          "exit_et", "exit", "how", "R", "note"]


def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, check=True).stdout


def flow_history(repo, ref="origin/main"):
    """{date: (첫 값, 첫 확인 ts, 최신 값)} — 커밋 순서대로."""
    out = {}
    for line in reversed(git(repo, "log", "--format=%H %ct", ref, "--", "data/flows.json").split("\n")):
        if not line.strip():
            continue
        h, ct = line.split()
        try:
            d = json.loads(git(repo, "show", f"{h}:data/flows.json"))
        except Exception:
            continue
        for row in ((d.get("etf") or {}).get("days") or []):
            tot = row.get("total")
            if tot is None:
                continue
            if row["date"] not in out:
                out[row["date"]] = [tot, int(ct), tot]
            else:
                out[row["date"]][2] = tot
    return out


def bars(repo, ref="origin/main"):
    b = json.loads(git(repo, "show", f"{ref}:output/bars_1h.json"))
    b = sorted({x["t"]: x for x in b}.values(), key=lambda x: x["t"])[:-1]   # 마지막 봉은 미완성일 수 있어 제외
    return b


def atr4(b1):
    """완성 4H 봉 마감 시각 → Wilder ATR14."""
    g = {}
    for x in b1:
        g.setdefault(x["t"] - x["t"] % H4, []).append(x)
    rows = []
    for k in sorted(g):
        v = g[k]
        if len(v) == 4:
            rows.append((k + H4, max(y["h"] for y in v), min(y["l"] for y in v), v[-1]["c"]))
    res, a = {}, None
    for i in range(1, len(rows)):
        _, h, l, _c = rows[i]; pc = rows[i - 1][3]
        tr = max(h - l, abs(h - pc), abs(l - pc))
        if i <= 14:
            a = tr if a is None else a + tr
            if i == 14:
                a /= 14; res[rows[i][0]] = a
        else:
            a += (tr - a) / 14; res[rows[i][0]] = a
    return res


def entry_ts(date):
    d = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=ET) + timedelta(days=1)
    return int(d.replace(hour=11).timestamp())


def et(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%Y-%m-%d %H:%M") if ts else ""


def simulate(b1, atr, j, sd):
    T = [x["t"] for x in b1]
    e = b1[j]["o"]
    a0 = None
    for tc in sorted(atr):
        if tc <= T[j]:
            a0 = atr[tc]
    if a0 is None:
        return None
    d = 1.5 * a0
    if d / e > 0.12:
        return dict(status="건너뜀", note="SL 12% 초과", entry=e)
    cur, ext, end = e - sd * d, None, T[j] + 14 * 86400
    for k in range(j, len(b1)):
        x = b1[k]
        if x["t"] >= end:
            px, how = x["o"], "시간 청산"; break
        if (x["l"] <= cur) if sd > 0 else (x["h"] >= cur):
            base = min(x["o"], cur) if sd > 0 else max(x["o"], cur)
            px, how = base * (1 - sd * SLIP), "SL·트레일링"; break
        tclose = x["t"] + 3600
        if tclose % H4 == 0 and tclose in atr:
            ext = x["c"] if ext is None else (max(ext, x["c"]) if sd > 0 else min(ext, x["c"]))
            nsl = ext - sd * 3.0 * atr[tclose]
            cur = max(cur, nsl) if sd > 0 else min(cur, nsl)
    else:
        last = b1[-1]["c"]
        R = ((last - e) * sd - FEE * (e + last)) / d
        return dict(status="보유중", entry=e, sl0=e - sd * d, cur_sl=cur, R=R, exit_t=None, px=None, how="")
    R = ((px - e) * sd - FEE * (e + px)) / d
    return dict(status="종결", entry=e, sl0=e - sd * d, exit_t=x["t"], px=px, how=how, R=R)


def run(repo, ledger, since):
    since_ts = int(datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=ET).timestamp())
    old = {}
    if os.path.exists(ledger):
        with open(ledger, encoding="utf-8") as f:
            old = {r["date"]: r for r in csv.DictReader(f)}
    fh = flow_history(repo); b1 = bars(repo); atr = atr4(b1)
    T = [x["t"] for x in b1]
    rows, busy = [], -1
    for date in sorted(set(fh) | set(old)):
        te = entry_ts(date)
        if te < since_ts:
            continue
        if date in old and old[date]["status"] in ("종결", "건너뜀", "보유 중 신호", "데이터 범위 밖"):
            r = old[date]; rows.append(r)
            if r["status"] == "종결" and r["exit_et"]:
                busy = max(busy, int(datetime.strptime(r["exit_et"], "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp()))
            continue
        first, seen, last = fh.get(date, [None, None, None])
        if last is None:
            continue
        note = []
        if first is not None and (abs(first) >= THR) != (abs(last) >= THR):
            note.append(f"부분 집계 차이: 처음 {first:+.1f} → 최신 {last:+.1f}")
        r = dict(date=date, total_first=first, total_last=last, first_seen_et=et(seen), side="", status="신호 없음",
                 entry_et="", entry="", sl0="", exit_et="", exit="", how="", R="", note="; ".join(note))
        if abs(last) >= THR:
            sd = 1 if last > 0 else -1; r["side"] = "롱" if sd > 0 else "숏"
            j = next((i for i, t in enumerate(T) if t >= te), None)
            if j is None:
                r["status"] = "진입 대기"
            elif te < busy:
                r["status"] = "보유 중 신호"
            elif j == 0:
                r["status"] = "데이터 범위 밖"
            else:
                s = simulate(b1, atr, j, sd)
                if s is None:
                    r["status"] = "ATR 부족"
                else:
                    r.update(status=s["status"], entry_et=et(T[j]), entry=round(s["entry"], 1),
                             sl0=round(s.get("sl0", 0), 1), exit_et=et(s.get("exit_t")),
                             exit=round(s["px"], 1) if s.get("px") else "", how=s.get("how", ""),
                             R=round(s["R"], 3) if "R" in s else "")
                    if s.get("note"):
                        r["note"] = "; ".join(filter(None, [r["note"], s["note"]]))
                    if s["status"] == "종결":
                        busy = s["exit_t"]
                    elif s["status"] == "보유중":
                        busy = 10**12
        rows.append(r)
    os.makedirs(os.path.dirname(os.path.abspath(ledger)), exist_ok=True)
    with open(ledger, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS); w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    closed = [float(r["R"]) for r in rows if r["status"] == "종결" and r["R"] != ""]
    cum, peak, dd, streak, cs = 0.0, 0.0, 0.0, 0, 0
    for x in closed:
        cum += x; peak = max(peak, cum); dd = min(dd, cum - peak)
        cs = cs + 1 if x <= 0 else 0; streak = max(streak, cs)
    return dict(since=since, bars_end_et=et(T[-1]) if T else "", closed_n=len(closed),
                mean_R=round(sum(closed) / len(closed), 3) if closed else None, cum_R=round(cum, 3),
                win=round(sum(x > 0 for x in closed) / len(closed), 3) if closed else None, max_dd_R=round(dd, 3),
                max_losing_streak=streak,
                open=[r for r in rows if r["status"] in ("보유중", "진입 대기")],
                mismatches=[r for r in rows if "부분 집계" in (r.get("note") or "")],
                signals=[r for r in rows if r.get("side")])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--main", required=True); p.add_argument("--ledger", required=True)
    p.add_argument("--since", default="2026-12-11"); p.add_argument("--json", action="store_true")
    a = p.parse_args()
    res = run(a.main, a.ledger, a.since)
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
