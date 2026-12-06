"""섹터 분석용 데이터 사전 수집 (Yahoo Finance 공개 차트 API, 키 불필요).

실행: python -m monitor.sector
결과: output/sector.md (예약 작업이 읽는 요약), output/sector.json
조회 실패한 종목은 '확인 불가'로 남기고 나머지는 계속 진행한다.
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

UA = {"User-Agent": "Mozilla/5.0 (sector-monitor/1.0)"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
ET = ZoneInfo("America/New_York")
KST = ZoneInfo("Asia/Seoul")
OUT = Path(__file__).resolve().parent.parent / "output"

US_BENCH = ("SPY", "S&P500")
US_SECTORS = [
    ("XLK", "기술"), ("SMH", "반도체"), ("XLF", "금융"), ("XLE", "에너지"),
    ("XLV", "헬스케어"), ("XLI", "산업재"), ("XLY", "임의소비재"), ("XLP", "필수소비재"),
    ("XLU", "유틸리티"), ("XLC", "커뮤니케이션"), ("XLB", "소재"), ("XLRE", "부동산"),
]
US_MACRO = [
    ("^TNX", "미 10년물(%)"), ("^IRX", "미 13주물(%)"), ("DX-Y.NYB", "달러인덱스"),
    ("^VIX", "VIX"), ("CL=F", "WTI 유가"), ("^IXIC", "나스닥"),
]
KR_BENCH = ("^KS11", "코스피")
KR_SECTORS = [  # 섹터 대표 ETF (KRX)
    ("091160.KS", "반도체(KODEX 반도체)"), ("305720.KS", "2차전지(KODEX 2차전지산업)"),
    ("091180.KS", "자동차(KODEX 자동차)"), ("466920.KS", "조선(SOL 조선TOP3플러스)"),
    ("449450.KS", "방산(PLUS K방산)"), ("244580.KS", "바이오(KODEX 바이오)"),
    ("091170.KS", "은행(KODEX 은행)"), ("102970.KS", "증권(KODEX 증권)"),
    ("365000.KS", "인터넷(TIGER 인터넷TOP10)"), ("228790.KS", "화장품(TIGER 화장품)"),
]
KR_MACRO = [
    ("^KQ11", "코스닥"), ("KRW=X", "원/달러"), ("^SOX", "필라델피아 반도체"),
]


def closes(sym, tries=3):
    """일봉 종가 [(date, close)] 오래된 순. 실패 시 None."""
    for i in range(tries):
        try:
            r = requests.get(URL.format(sym=sym), params={"range": "3mo", "interval": "1d"},
                             headers=UA, timeout=20)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            ts = res["timestamp"]
            cl = res["indicators"]["quote"][0]["close"]
            rows = [(datetime.fromtimestamp(t, timezone.utc), c) for t, c in zip(ts, cl) if c is not None]
            # 마지막 봉 종가가 비어 빠진 경우 메타의 최신 정규장 가격으로 보완
            meta = res.get("meta", {})
            mp, mt = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
            if mp and mt:
                xtz = ZoneInfo(meta.get("exchangeTimezoneName") or "UTC")
                mdt = datetime.fromtimestamp(mt, timezone.utc)
                if not rows or mdt.astimezone(xtz).date() > rows[-1][0].astimezone(xtz).date():
                    rows.append((mdt, mp))
            return rows or None
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (i + 1))
    return None


def pct(rows, n):
    if not rows or len(rows) <= n:
        return None
    return (rows[-1][1] / rows[-1 - n][1] - 1) * 100


def stats(sym, name, tz):
    rows = closes(sym)
    if not rows:
        return {"sym": sym, "name": name, "ok": False}
    return {
        "sym": sym, "name": name, "ok": True,
        "last": rows[-1][1], "date": rows[-1][0].astimezone(tz).strftime("%m/%d"),
        "d1": pct(rows, 1), "w1": pct(rows, 5), "m1": pct(rows, 21),
    }


def f(v, nd=1, sign=True):
    if v is None:
        return "확인 불가"
    return f"{v:+.{nd}f}" if sign else f"{v:,.{nd}f}"


def table(bench, items, title):
    lines = [f"## {title} (기준 {bench.get('date', '?')}, 벤치마크 {bench['name']} "
             f"1주 {f(bench.get('w1'))}% / 1개월 {f(bench.get('m1'))}%)",
             "섹터 | 티커 | 1일% | 1주% | 1개월% | 상대강도 1주 | 상대강도 1개월", "---|---|---|---|---|---|---"]
    ok = [x for x in items if x["ok"]]
    for x in items:
        x["rs_w1"] = x["w1"] - bench["w1"] if x["ok"] and x.get("w1") is not None and bench.get("w1") is not None else None
        x["rs_m1"] = x["m1"] - bench["m1"] if x["ok"] and x.get("m1") is not None and bench.get("m1") is not None else None
    for x in sorted(items, key=lambda x: (x["rs_w1"] is None, -(x["rs_w1"] or 0))):
        if not x["ok"]:
            lines.append(f"{x['name']} | {x['sym']} | 확인 불가 | | | |")
            continue
        lines.append(f"{x['name']} | {x['sym']} | {f(x['d1'])} | {f(x['w1'])} | {f(x['m1'])} | "
                     f"{f(x['rs_w1'])} | {f(x['rs_m1'])}")
    lines.append(f"(조회 성공 {len(ok)}/{len(items)}, 정렬 = 1주 상대강도 높은 순, 상대강도 = 섹터% − 벤치마크% (%p))")
    return lines


def macro(items, title):
    lines = [f"## {title}", "지표 | 값 | 1일% | 1주% | 기준일", "---|---|---|---|---"]
    for x in items:
        if not x["ok"]:
            lines.append(f"{x['name']} | 확인 불가 | | |")
        else:
            lines.append(f"{x['name']} | {f(x['last'], 2, False)} | {f(x['d1'])} | {f(x['w1'])} | {x['date']}")
    return lines


def main():
    now = datetime.now(timezone.utc)
    us_b = stats(*US_BENCH, ET)
    us = [stats(s, n, ET) for s, n in US_SECTORS]
    us_m = [stats(s, n, ET) for s, n in US_MACRO]
    kr_b = stats(*KR_BENCH, KST)
    kr = [stats(s, n, KST) for s, n in KR_SECTORS]
    kr_m = [stats(s, n, KST) for s, n in KR_MACRO]

    md = [f"# 섹터 데이터 (생성 {now.astimezone(ET):%m/%d %H:%M} ET · {now.astimezone(KST):%m/%d %H:%M} KST)",
          "출처: Yahoo Finance 일봉 종가. 1주 = 5거래일, 1개월 = 21거래일. 수급·뉴스·이벤트는 포함하지 않음.", ""]
    md += table(us_b, us, "미국 섹터 ETF") + [""] + macro(us_m, "미국 매크로") + [""]
    md += table(kr_b, kr, "한국 섹터 ETF") + [""] + macro([kr_b] + kr_m, "한국 매크로")
    OUT.mkdir(exist_ok=True)
    (OUT / "sector.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (OUT / "sector.json").write_text(json.dumps(
        {"generated_utc": now.isoformat(), "us_bench": us_b, "us": us, "us_macro": us_m,
         "kr_bench": kr_b, "kr": kr, "kr_macro": kr_m}, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8")
    fails = [x["sym"] for x in [us_b, kr_b] + us + us_m + kr + kr_m if not x["ok"]]
    print("sector.md 작성 완료" + (f" · 조회 실패: {', '.join(fails)}" if fails else ""))


if __name__ == "__main__":
    main()
