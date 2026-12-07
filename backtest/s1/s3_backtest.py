"""S3 실시간 모드: 돌파 후 리테스트 지정가 + TP/SL 동시 설정 (사전 등록, 2026-12-06).

사용자 조건: ET 08~23시만 대응 가능, 시장가 대신 지정가, 진입과 동시에 TP·SL.
- 판단 시점: ET 08:00~22:00 사이 매시간 1H 봉 마감 직후
- 방향: 일봉(UTC) MA50·MA200 둘 다 위 = 롱만 / 둘 다 아래 = 숏만
- 신호: 방금 마감된 1H 종가가 직전 N개 1H 봉 최고(롱)/최저(숏) 돌파 → 그 레벨에 리테스트 지정가
- 지정가 유효: 걸어둔 뒤 12시간, 단 ET 23시가 되면 미체결 취소(밤사이 미체결 주문 없음).
  진입 전 가격이 TP 방향으로 TP 거리의 절반 넘게 가면 취소
- SL = 진입 ∓ max(2%, 1×ATR4H) (6% 초과면 건너뜀), TP = 진입 ± 2R (진입과 동시에 설정, 이후 수정 없음)
- 체결 봉은 SL만 확인(보수적), 같은 봉 SL·TP 동시면 SL. 최장 보유 5일(시간 청산은 그 시각 이후 첫 ET 08시 봉 시가)
- 포지션 1개, 지정가 대기 1개, 하루(ET) 신규 2건, 하루 −2R 잠금
- 비용: 수수료 왕복 0.02%/0.10%, SL 슬리피지 0.1%(지정가 진입은 0), Deribit 펀딩 실제값
보고: N = 24/48/120 모두(결과로 하나를 고르지 않음), TP 2R 본안 + 1.5R·3R 민감도
"""
import csv
import itertools
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
D = sys.argv[1]
sys.path.insert(0, "/home/claude/bt")
from s2_backtest import load, prep  # noqa: E402


def run(bars, fund, pre, fee, look=48, tp_r=2.0):
    idx, atr4_at, ma = pre
    trades = []
    order = None   # {"side","lv","sl","tp","slp","exp","made"}
    pos = None
    day_n, day_R = {}, {}
    start = bars[0]["t"] + 86400 * 210
    for i in range(len(bars)):
        b = bars[i]
        t = b["t"]
        if t < start:
            continue
        hour = datetime.fromtimestamp(t, ET).hour  # 이 봉 시작 시각(ET)
        # ---- 보유 포지션: 이 봉에서 SL/TP ----
        if pos:
            s = pos["side"]
            if i > pos["ei"]:
                pos["fund"] += fund.get(t, 0.0) * s
            hit_sl = (b["l"] <= pos["sl"]) if s > 0 else (b["h"] >= pos["sl"])
            hit_tp = i > pos["ei"] and ((b["h"] >= pos["tp"]) if s > 0 else (b["l"] <= pos["tp"]))
            R = None
            if hit_sl:
                R = -(pos["slp"] + fee + 0.1) / pos["slp"]
                why = "SL"
            elif hit_tp:
                R = (tp_r * pos["slp"] - fee) / pos["slp"]
                why = "TP"
            elif t - pos["et"] >= 5 * 86400 and hour == 8:
                R = ((b["o"] - pos["e"]) / pos["e"] * 100 * s - fee) / pos["slp"]
                why = "시간"
            if R is not None:
                R -= pos["fund"] / pos["slp"]
                trades.append({"t": pos["et"], "side": s, "R": R, "why": why, "slp": pos["slp"]})
                d = datetime.fromtimestamp(t, ET).date()
                day_R[d] = day_R.get(d, 0) + R
                pos = None
        # ---- 대기 지정가: 이 봉에서 체결/취소 ----
        if order and not pos:
            s = order["side"]
            if hour == 23 or t >= order["exp"]:
                order = None
            else:
                half = order["lv"] + (order["tp"] - order["lv"]) * 0.5
                filled = (b["l"] <= order["lv"]) if s > 0 else (b["h"] >= order["lv"])
                if filled:
                    e = order["lv"]
                    pos = {"side": s, "e": e, "sl": order["sl"], "tp": order["tp"], "slp": order["slp"],
                           "ei": i, "et": t, "fund": 0.0}
                    order = None
                    d = datetime.fromtimestamp(t, ET).date()
                    day_n[d] = day_n.get(d, 0) + 1
                    # 체결 봉 SL 확인(보수적)
                    if (b["l"] <= pos["sl"]) if s > 0 else (b["h"] >= pos["sl"]):
                        R = -(pos["slp"] + fee + 0.1) / pos["slp"]
                        trades.append({"t": t, "side": s, "R": R, "why": "SL", "slp": pos["slp"]})
                        day_R[d] = day_R.get(d, 0) + R
                        pos = None
                elif (s > 0 and b["h"] >= half) or (s < 0 and b["l"] <= half):
                    order = None
        # ---- 이 봉 마감 직후 판단 (마감 시각 ET 08~22시) ----
        close_hour = datetime.fromtimestamp(t + 3600, ET).hour
        if pos or order or not (8 <= close_hour <= 22) or i < look + 5:
            continue
        d = datetime.fromtimestamp(t + 3600, ET).date()
        if day_n.get(d, 0) >= 2 or day_R.get(d, 0) <= -2:
            continue
        d0 = (t + 3600) - (t + 3600) % 86400
        m50, m200 = ma.get(d0, (None, None))
        a4 = atr4_at.get(t)
        if not (m50 and m200 and a4):
            continue
        c = b["c"]
        side = 1 if c > m50 and c > m200 else -1 if c < m50 and c < m200 else 0
        if not side:
            continue
        win = bars[i - look:i]
        lv = max(x["h"] for x in win) if side > 0 else min(x["l"] for x in win)
        if not ((side > 0 and c > lv) or (side < 0 and c < lv)):
            continue
        dist = max(lv * 0.02, a4)
        if dist / lv * 100 > 6:
            continue
        order = {"side": side, "lv": lv, "sl": lv - dist * side, "tp": lv + tp_r * dist * side,
                 "slp": dist / lv * 100, "exp": t + 3600 + 12 * 3600}
    return trades


if __name__ == "__main__":
    bars, fund = load()
    pre = prep(bars)
    out = {}
    for look, tpr, fee in itertools.product((24, 48, 120), (1.5, 2.0, 3.0), (0.02, 0.10)):
        out[f"{look}_{tpr}_{fee}"] = run(bars, fund, pre, fee, look, tpr)
    json.dump(out, open("/home/claude/bt/result_s3.json", "w"))
    print({k: len(v) for k, v in out.items() if k.endswith("_2.0_0.02")})
