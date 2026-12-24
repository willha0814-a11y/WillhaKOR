"""거래소별 롱/숏 비율 (수급과 같은 1시간 주기): OKX 한 곳(OI 약 11%) 의존을 줄이는 쏠림 확인용 참고값.

접근 확인(2026-12-24 GitHub Actions):
- 비트겟: 전체 계정비(고래 구분 없음)
- 게이트: 전체 계정비 · 상위 사용자 금액비/계정비(상위 계정은 약 120개로 표본이 작다)
- 바이낸스: 실시간 API는 미국 서버 차단(451) → 공개 일별 파일(data.binance.vision, 전날까지, UTC)로 하루 늦은 값
- 바이빗: 차단(403)이라 제외. OKX 값은 flows.okx()가 이미 수집한다
고래 정의가 거래소마다 달라 평균·합산하지 않고 나란히 보여 준다. 매매 신호에 쓰지 않는다.
"""
import csv
import io
import time
import zipfile
from datetime import datetime, timedelta, timezone

import requests

UA = {"User-Agent": "Mozilla/5.0 (btc-swing-monitor)"}
BITGET = "https://api.bitget.com/api/v2/mix/market/account-long-short"
GATE = "https://api.gateio.ws/api/v4/futures/usdt/contract_stats"
BINANCE = "https://data.binance.vision/data/futures/um/daily/metrics/BTCUSDT/BTCUSDT-metrics-{}.zip"
WEEK = 7 * 86400
KEYS = (("all", "전체 계정"), ("top_pos", "고래 금액"), ("top_acct", "고래 계정"))


def _get(url, params=None, raw=False, tries=2):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=20)
            if raw and r.status_code == 404:
                return None                      # 아직 올라오지 않은 일별 파일
            r.raise_for_status()
            return r.content if raw else r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]}: {last}")


# ---------- 계산 (외부 호출 없음) ----------
def long_pct(ratio):
    """롱/숏 비율 → 롱 비율 %. 값이 없거나 음수면 None."""
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        return None
    return round(r / (1 + r) * 100, 4) if r >= 0 else None


def _at(rows, t):
    """rows [(초, 값)] 중 t 이하 마지막 값(없으면 None)."""
    best = None
    for ts, v in sorted(rows, key=lambda x: x[0]):
        if ts <= t:
            best = v
    return best


def parse_bitget(hourly, daily, now_s):
    h = [(int(x["ts"]) // 1000, long_pct(x["longShortAccountRatio"])) for x in hourly]
    d = [(int(x["ts"]) // 1000, long_pct(x["longShortAccountRatio"])) for x in daily]
    ts, v = max(h, key=lambda x: x[0])
    return {"ts": ts, "all": v, "all_7d": _at(d, now_s - WEEK)}


def parse_gate(hourly, daily, now_s):
    cols = (("all", "lsr_account"), ("top_pos", "top_lsr_size"), ("top_acct", "top_lsr_account"))
    last = max(hourly, key=lambda x: x["time"])
    out = {"ts": int(last["time"])}
    for k, c in cols:
        out[k] = long_pct(last.get(c))
        out[k + "_7d"] = _at([(int(x["time"]), long_pct(x.get(c))) for x in daily], now_s - WEEK)
    return out


def parse_binance(blob):
    """일별 metrics zip → 그날 마지막 5분 값(파일 안 행 순서는 믿지 않는다)."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode())))
    r = max(rows, key=lambda x: x["create_time"])
    ts = datetime.strptime(r["create_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return {"ts": int(ts.timestamp()), "all": long_pct(r["count_long_short_ratio"]),
            "top_pos": long_pct(r["sum_toptrader_long_short_ratio"]),
            "top_acct": long_pct(r["count_toptrader_long_short_ratio"])}


# ---------- 수집 ----------
def bitget(now_s):
    q = {"symbol": "BTCUSDT"}
    return parse_bitget(_get(BITGET, {**q, "period": "1h"})["data"], _get(BITGET, {**q, "period": "1Dutc"})["data"], now_s)


def gate(now_s):
    q = {"contract": "BTC_USDT"}
    return parse_gate(_get(GATE, {**q, "interval": "1h", "limit": 2}), _get(GATE, {**q, "interval": "1d", "limit": 9}), now_s)


def binance(now_s):
    today = datetime.fromtimestamp(now_s, timezone.utc).date()
    for back in (1, 2):                          # 전날 파일이 아직 없으면 그 전날
        day = today - timedelta(days=back)
        blob = _get(BINANCE.format(day), raw=True)
        if blob:
            out = {**parse_binance(blob), "date": day.isoformat()}
            break
    else:
        raise RuntimeError("일별 파일 없음")
    try:
        old = _get(BINANCE.format(day - timedelta(days=7)), raw=True, tries=1)
        out.update({k + "_7d": v for k, v in parse_binance(old).items() if k != "ts"} if old else {})
    except Exception:  # noqa: BLE001
        pass                                     # 7일 전 값만 비운다
    return out


def collect(now_s):
    out, errors = {}, []
    for name, fn in (("비트겟", bitget), ("게이트", gate), ("바이낸스", binance)):
        try:
            out[name] = fn(now_s)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}({str(e)[:60]})")
    return {"ex": out, "errors": errors}


# ---------- 요약 줄 ----------
def with_okx(ex, okx):
    """OKX(flows.okx의 비율)를 같은 형식으로 맨 앞에 붙인다."""
    o = okx or {}
    row = {}
    for k, src in (("all", "ls_ratio"), ("top_pos", "top_pos"), ("top_acct", "top_acct")):
        row[k], row[k + "_7d"] = long_pct(o.get(src)), long_pct(o.get(src + "_7d_ago"))
    return {**({"OKX": row} if any(v is not None for v in row.values()) else {}), **ex}


def render(p, okx=None):
    if not p:
        return []
    ex = with_okx(p.get("ex") or {}, okx)
    L = []
    for k, name in KEYS:
        parts = []
        for n, r in ex.items():
            if r.get(k) is None:
                continue
            day = f"[{r['date'][5:].replace('-', '/')}]" if r.get("date") else ""
            ago = f"({r[k + '_7d']:.0f}%)" if r.get(k + "_7d") is not None else ""
            parts.append(f"{n}{day} {r[k]:.0f}%{ago}")
        if parts:
            L.append(f"  - {name}: " + " · ".join(parts))
    if L:
        L.insert(0, "- 롱 비율(거래소별, 괄호 = 7일 전, [날짜] = 하루 늦은 일별 값 · 고래 기준은 거래소마다 다름, 쏠림 확인용)")
    if p.get("errors"):
        L.append("- 롱/숏 비율 조회 실패: " + ", ".join(p["errors"]))
    return L
