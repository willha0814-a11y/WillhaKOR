"""BTC 속보 필터: 무료 RSS 뉴스를 모아 시장 변동성을 크게 키울 만한 것만 골라 텔레그램으로 보낸다.

판단 방식 (API 키·추가 비용 없음):
  1) 제목 키워드 점수: 해킹·파산·규제 소송·ETF 승인/거절·금리 결정·정부 매도 등은 높게,
     가격 전망·칼럼·'~할 수도' 같은 잡음은 감점.
  2) 여러 매체가 같은 사건을 동시에 다루면 가산 (큰 뉴스일수록 여러 곳에 동시에 뜸).
  3) 최근 1시간 가격이 크게 움직였으면 가산 (시장이 실제로 반응 중).
  점수가 config.yaml news.min_score 이상일 때만 발송. 수면 시간엔 news.quiet_min_score 이상만.
"""
import hashlib
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import requests

ET_TZ = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (btc-monitor news filter)"}

DEFAULT_FEEDS = [
    {"name": "CoinDesk", "url": "https://www.coindesk.com/arc/outboundfeeds/rss/"},
    {"name": "Cointelegraph", "url": "https://cointelegraph.com/rss"},
    {"name": "The Block", "url": "https://www.theblock.co/rss.xml"},
    {"name": "Decrypt", "url": "https://decrypt.co/feed"},
    {"name": "Bitcoin Magazine", "url": "https://bitcoinmagazine.com/feed"},
    # 통신사·경제지(Reuters·Bloomberg 등) 기사는 Google 뉴스 검색으로 모은다
    {"name": "Google 뉴스", "url": "https://news.google.com/rss/search?q=bitcoin+OR+crypto+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "Google 뉴스(거시)", "macro": True,
     "url": "https://news.google.com/rss/search?q=Fed+OR+FOMC+OR+Powell+OR+CPI+OR+tariff+when:1d&hl=en-US&gl=US&ceid=US:en"},
]

# (정규식, 점수, 분류) — 제목(영문) 기준, 대소문자 무시. 한 분류에서는 가장 높은 점수 하나만 반영.
RULES = [
    (r"\b(hack(ed|er|ers)?|exploit(ed)?|stolen|drain(ed)?|breach)\b", 4, "해킹·도난"),
    (r"\b(halt(s|ed)?|suspend(s|ed)?|freez(e|es)|pause[sd]?) (all )?(withdrawals|deposits|trading)\b", 4, "거래소 사고"),
    (r"\b(bankrupt(cy)?|insolven(t|cy)|collapse[sd]?|chapter 11)\b", 4, "파산·붕괴"),
    (r"\b(depeg(ged|s)?|de-peg|loses? (its )?peg)\b", 4, "스테이블코인"),
    (r"\b(sec|doj|cftc|justice department|prosecutors?)\b.*\b(sues?|sued|charges?|charged|indict(s|ed|ment)?|lawsuit|arrest(s|ed)?)\b", 3, "규제·소송"),
    (r"\b(ban(s|ned)?|outlaw(s|ed)?|crackdown)\b.*\b(bitcoin|crypto|mining|exchanges?)\b|\b(bitcoin|crypto)\b.*\bban(s|ned)?\b", 3, "규제·소송"),
    (r"\betfs?\b.*\b(approv(e|es|ed|al)|reject(s|ed|ion)?|den(y|ies|ied)|green ?light)\b"
     r"|\b(approv(e|es|ed)|reject(s|ed)?|den(y|ies|ied))\b.*\betfs?\b", 3, "ETF"),
    (r"\b(strategic (bitcoin )?reserve|executive order)\b", 3, "정책"),
    (r"\b(rate (cut|hike)s?|(cuts?|hikes?|raises?|holds?|keeps?) (interest )?rates?)\b", 3, "금리"),
    (r"\bemergency (meeting|cut|rate|action|order)\b|\bsurprise (cut|hike)\b", 2, "긴급"),
    (r"\b(mt\.? ?gox|silk road)\b|\bgovernment\b.*\b(sells?|moves?|transfers?)\b.*\b(bitcoin|btc)\b", 3, "대량 매도 우려"),
    (r"\bliquidat\w*\b.*\$\s?\d+(\.\d+)?\s?(b|bn|billion)\b|\$\s?\d+(\.\d+)?\s?(b|bn|billion)\b.*\bliquidat\w*", 3, "대량 청산"),
    (r"\b(war|missile|invasion|airstrikes?|nuclear)\b", 2, "지정학"),
    (r"\btariffs?\b", 2, "관세"),
    (r"\b(fomc|powell|fed chair|cpi|inflation (data|report)|jobs report|nonfarm|payrolls)\b", 2, "거시 지표"),
    (r"\b(blackrock|ibit|fidelity)\b|\betfs?\b.*\b(record|outflows?|inflows?)\b", 2, "ETF 수급"),
    (r"\b(saylor|microstrategy|strategy (buys|sells|adds))\b", 2, "기관 매매"),
    (r"\b(binance|coinbase|tether|usdt|circle|usdc)\b", 1, "주요 기업"),
    (r"\btrump\b", 1, "트럼프"),
    (r"\b(crash(es|ed)?|plunge[sd]?|tumble[sd]?|soar(s|ed)?|surge[sd]?|all-time high|record high)\b", 1, "급변 보도"),
]
NOISE = [
    r"\bprice (prediction|analysis|forecast)\b", r"\b(could|might)\b", r"\bhere'?s (why|what|how)\b",
    r"\bhow to\b", r"\btop \d+\b", r"\b(opinion|op-ed|podcast|interview|sponsored|guide|explained|review)\b",
    r"\b(airdrop|memecoin|meme coin|nft)\b", r"\b(analyst|trader)s? (says?|warns?|predicts?)\b", r"\?$",
    r"\b(weekly|daily) (recap|roundup|wrap)\b",
]
STOP = set("the a an of to in on for and or with as at by from is are be its it this that after over into amid new says say said will has have bitcoin btc crypto".split())


# ---------- 수집 ----------
def _text(el, *tags):
    for t in tags:
        x = el.find(t)
        if x is not None:
            if x.text and x.text.strip():
                return x.text.strip()
            if x.get("href"):
                return x.get("href")
    return ""


def _ts(s):
    if not s:
        return None
    try:
        return int(parsedate_to_datetime(s).timestamp())
    except Exception:  # noqa: BLE001
        pass
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except Exception:  # noqa: BLE001
        return None


def parse_feed(xml_text, name, macro=False):
    """RSS 2.0 / Atom 둘 다 처리 → [{id,title,link,source,ts,macro}]"""
    items = []
    root = ET.fromstring(xml_text)
    atom = "{http://www.w3.org/2005/Atom}"
    nodes = root.findall(".//item") or root.findall(f".//{atom}entry")
    for n in nodes:
        title = _text(n, "title", f"{atom}title")
        link = _text(n, "link", f"{atom}link", "guid", f"{atom}id")
        ts = _ts(_text(n, "pubDate", f"{atom}published", f"{atom}updated", "{http://purl.org/dc/elements/1.1/}date"))
        if not title:
            continue
        src = name
        if name.startswith("Google"):  # 제목 끝 ' - Reuters' → 실제 매체 이름
            m = re.match(r"^(.*)\s+-\s+([^-]{2,40})$", title)
            if m:
                title, src = m.group(1).strip(), m.group(2).strip()
        title = re.sub(r"\s+", " ", title)
        items.append({"id": hashlib.sha1((link or title).encode()).hexdigest()[:12], "title": title,
                      "link": link, "source": src, "ts": ts, "macro": macro})
    return items


def fetch_all(feeds=None, timeout=8):
    items, errors = [], []
    for f in feeds or DEFAULT_FEEDS:
        try:
            r = requests.get(f["url"], headers=UA, timeout=timeout)
            r.raise_for_status()
            items += parse_feed(r.content, f["name"], f.get("macro", False))
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{f['name']}({type(ex).__name__})")
    return items, errors


# 같은 뜻 다른 낱말을 하나로 (중복 기사 묶기: "raise rates" = "rate hikes")
SYNONYM = {"raise": "hike", "raises": "hike", "raised": "hike", "raising": "hike", "hikes": "hike", "hiked": "hike",
           "hiking": "hike", "increase": "hike", "rates": "rate", "cuts": "cut", "cutting": "cut",
           "lower": "cut", "lowers": "cut", "federal": "fed", "reserve": "fed", "tariffs": "tariff"}

# 테마 묶기 기본 분류(사건이 아니라 같은 이야기의 반복 보도가 많은 분류)
THEME_CATS = ["금리", "거시 지표", "관세", "트럼프", "지정학", "정책", "ETF 수급", "기관 매매", "주요 기업"]


# ---------- 점수 ----------
def words(title):
    out = set()
    for w in re.findall(r"[a-z0-9$]+", title.lower()):
        if w in STOP or len(w) <= 2:
            continue
        out.add(SYNONYM.get(w, w))
    return out


def similar(a, b):
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    inter = len(wa & wb)
    return inter >= 3 and inter / min(len(wa), len(wb)) >= 0.5


def score_title(title, macro=False):
    t = title.lower()
    best = {}
    for pat, pts, cat in RULES:
        if re.search(pat, t):
            best[cat] = max(best.get(cat, 0), pts)
    s = sum(best.values())
    if macro and not any(c in best for c in ("금리", "긴급", "거시 지표", "관세", "지정학", "정책")):
        return 0, []  # 거시 피드는 거시 사건만
    if any(re.search(p, t) for p in NOISE):
        s -= 3
    cats = sorted(best, key=lambda c: -best[c])
    return s, cats


def pick(items, state, now_s, cfg, move_1h_pct=None, quiet=False):
    """발송할 뉴스 고르기. state['news']에 본 기사·보낸 사건을 기록한다."""
    ns = state.setdefault("news", {})
    first_run = "seen" not in ns
    seen = set(ns.get("seen", []))
    sent = ns.get("sent", [])  # [{t,title}]
    max_age = cfg.get("max_age_minutes", 90) * 60
    fresh = [i for i in items if i["ts"] and 0 <= now_s - i["ts"] <= max_age]

    out = []
    if not first_run:  # 첫 실행은 과거 기사 몰아 보내기 방지: 기록만 하고 발송 안 함
        min_score = cfg.get("quiet_min_score" if quiet else "min_score", 4)
        bonus_move = 0
        if move_1h_pct is not None:
            a = abs(move_1h_pct)
            bonus_move = 2 if a >= cfg.get("move_big_pct", 3) else 1 if a >= cfg.get("move_pct", 1.5) else 0
        recent_sent = [x for x in sent if now_s - x["t"] < cfg.get("story_cooldown_hours", 12) * 3600]
        day_sent = [x for x in sent if now_s - x["t"] < 86400]
        cands = []
        for it in fresh:
            if it["id"] in seen:
                continue
            base, cats = score_title(it["title"], it["macro"])
            if base <= 0:
                continue
            others = {o["source"] for o in fresh if o is not it and similar(o["title"], it["title"])} - {it["source"]}
            bonus_multi = 2 if len(others) >= 2 else 1 if others else 0
            total = base + bonus_multi + bonus_move
            # 같은 이야기 재발송 금지. 단 점수가 2 이상 높은 새 소식(예: 인상 '예상' → 인상 '결정')은 통과
            if total >= min_score and not any(similar(it["title"], x["title"]) and x.get("score", 99) > total - 2
                                              for x in recent_sent):
                cands.append({**it, "score": total, "cats": cats, "others": len(others)})
        cands.sort(key=lambda c: (-c["score"], -(c["ts"] or 0)))
        theme_sec = cfg.get("theme_cooldown_hours", 6) * 3600
        theme_cats = set(cfg.get("theme_cats", THEME_CATS))
        theme_recent = []
        for x in sent:
            if now_s - x["t"] >= theme_sec:
                continue
            th = x.get("theme")
            if th is None and "theme" not in x:  # 이전 기록은 제목으로 테마를 다시 판정
                cs = score_title(x.get("title", ""))[1]
                th = cs[0] if cs and cs[0] in theme_cats else None
            if th:
                theme_recent.append({"theme": th, "score": x.get("score", 0)})
        for c in cands:
            if len(out) >= cfg.get("max_per_run", 3) or len(day_sent) + len(out) >= cfg.get("max_per_day", 10):
                break
            if any(similar(c["title"], o["title"]) for o in out):
                continue
            # 테마 묶기: 같은 테마(대표 분류)를 최근에 같은 점수 이상으로 보냈으면 건너뜀(더 강한 소식만 통과)
            theme = c["cats"][0] if c["cats"] and c["cats"][0] in theme_cats else None
            if theme and any(x["theme"] == theme and x.get("score", 0) >= c["score"] for x in theme_recent + out):
                continue
            c["theme"] = theme
            out.append(c)
    for it in items:
        seen.add(it["id"])
    ns["seen"] = list(seen)[-600:] if len(seen) > 600 else list(seen)
    ns["sent"] = (sent + [{"t": now_s, "title": o["title"], "src": o["source"], "score": o["score"],
                           "theme": o.get("theme")} for o in out])[-30:]
    return out


def fmt(item, now_s, price=None, move_1h_pct=None, strong_score=6):
    ago = max(0, (now_s - item["ts"]) // 60) if item.get("ts") else None
    tag = "🚨 BTC 속보 [영향 매우 큼]" if item["score"] >= strong_score else "📰 BTC 뉴스 [영향 큼]"
    L = [f"{tag} · {'/'.join(item['cats'][:2]) or '기타'} (점수 {item['score']})", item["title"]]
    src = item["source"] + (f" 외 {item['others']}곳" if item.get("others") else "")
    L.append(f"출처: {src}" + (f" · {ago}분 전" if ago is not None else ""))
    if price:
        L.append(f"현재 {price:,.0f}" + (f" · 1시간 {move_1h_pct:+.1f}%" if move_1h_pct is not None else ""))
    if item["score"] >= strong_score:
        L.append("할 일: 보유 포지션 SL·청산가 확인 · 추격 진입 금지, 다음 분석 확인")
    if item.get("link"):
        L.append(item["link"])
    return "\n".join(L)


def run(state, now_s, cfg, price=None, move_1h_pct=None, quiet=False, fetch=fetch_all):
    """main.py에서 호출 → (보낼 메시지 목록, 수집 오류 목록)"""
    items, errors = fetch(cfg.get("feeds"))
    if not items:
        return [], errors
    picks = pick(items, state, now_s, cfg, move_1h_pct, quiet)
    return [fmt(p, now_s, price, move_1h_pct, cfg.get("strong_score", 6)) for p in picks], errors


if __name__ == "__main__":  # 수동 점검: python -m monitor.news  (발송 안 함, 점수만 출력)
    its, errs = fetch_all()
    now = int(time.time())
    print(f"기사 {len(its)}개, 오류 {errs}")
    for it in sorted(its, key=lambda x: -(x["ts"] or 0))[:60]:
        s, c = score_title(it["title"], it["macro"])
        age = (now - it["ts"]) // 60 if it["ts"] else "?"
        print(f"{s:>3} {age!s:>5}분 [{it['source'][:14]:<14}] {it['title'][:100]} {c}")
