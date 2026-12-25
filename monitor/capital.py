"""자금·기관 참고값 (수급과 같은 1시간 주기, 2026-12-24 사용자 지시로 추가).

- 스테이블코인 공급(DefiLlama, 달러 연동 합계): 코인 시장에 들어온 대기 자금의 증감
- CME 비트코인 선물 투자자별 포지션(CFTC TFF, 주간 보고·며칠 늦음): 자산운용사 = 방향성 수요에 가까움 /
  헤지펀드(leveraged funds) 숏은 현물·ETF 매수와 짝지은 차익거래가 많아 하락 베팅으로 읽지 않는다
표시 전용. 매매 신호·종합 방향 점수에 쓰지 않는다.
"""
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (btc-swing-monitor)"}
STABLE = "https://stablecoins.llama.fi/stablecoincharts/all"
CFTC = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"
CME_BTC = "133741"      # BITCOIN - CHICAGO MERCANTILE EXCHANGE (1계약 = 5 BTC)
DAY = 86400


def _get(url, params=None, tries=2):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def parse_stable(rows):
    s = sorted((int(r["date"]), float(r["totalCirculatingUSD"]["peggedUSD"])) for r in rows
               if (r.get("totalCirculatingUSD") or {}).get("peggedUSD"))
    t, v = s[-1]

    def chg(days):
        old = [x for ts, x in s if ts <= t - days * DAY]
        return round((v / old[-1] - 1) * 100, 2) if old else None
    return {"ts": t, "usd": v, "chg7": chg(7), "chg30": chg(30)}


def parse_cot(rows):
    r = max(rows, key=lambda x: x["report_date_as_yyyy_mm_dd"])
    n = lambda k: int(float(r[k]))  # noqa: E731
    out = {"date": r["report_date_as_yyyy_mm_dd"][:10]}
    for key, p, c in (("am", "asset_mgr_positions", "change_in_asset_mgr"), ("lev", "lev_money_positions", "change_in_lev_money")):
        lg, sh = n(p + "_long"), n(p + "_short")
        out[key] = {"long": lg, "short": sh, "net": lg - sh, "chg": n(c + "_long") - n(c + "_short")}
    return out


def stable():
    return parse_stable(_get(STABLE))


def cot():
    return parse_cot(_get(CFTC, {"cftc_contract_market_code": CME_BTC, "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": 2}))


def render(fl):
    L = []
    s = fl.get("stable")
    if s:
        ch = " · ".join(f"{d}일 {s[k]:+.1f}%" for d, k in ((7, "chg7"), (30, "chg30")) if s.get(k) is not None)
        L.append(f"- 스테이블코인 공급(DefiLlama, 달러 연동): ${s['usd'] / 1e9:.1f}B · {ch}")
    c = fl.get("cot")
    if c:
        f = lambda n, x: f"{n} 순 {x['net']:+,}(전주 대비 {x['chg']:+,} · 롱 {x['long']:,}/숏 {x['short']:,})"  # noqa: E731
        L.append(f"- CME 기관 포지션(CFTC 주간, {c['date'][5:].replace('-', '/')} 기준, 계약): {f('자산운용사', c['am'])} · "
                 f"{f('헤지펀드', c['lev'])} · 헤지펀드 숏은 차익거래 포함")
    return L
