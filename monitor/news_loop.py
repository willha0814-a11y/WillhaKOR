"""뉴스 빠른 확인: 15분 모니터 실행 사이 대기 시간에 뉴스만 1~2분 간격으로 확인해 텔레그램으로 보낸다.

monitor.yml '다음 실행 이어 달리기' 단계가 대기(sleep) 대신 이 루프를 돌린다.
  python -m monitor.news_loop --until <epoch초>
- 판단 규칙·상태(data/state.json의 news)는 monitor.news와 같다 → 다음 15분 실행과 중복 발송 없음.
- 현재가는 output/summary.json 값(최대 15분 전)을 쓰고, 1시간 변동 가산점은 15분 실행에서만 준다.
- 어떤 오류가 나도 루프만 건너뛰고 끝난다(이어 달리기를 끊지 않음).
"""
import argparse
import json
import time
from pathlib import Path

import yaml

from . import alerts as al
from . import news as nw

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "state.json"
SUMMARY = ROOT / "output" / "summary.json"


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def check_once(now_s, cfg, send=al.telegram, fetch=nw.fetch_all, state_path=STATE, summary_path=SUMMARY):
    """1회 확인 → 보낸 메시지 수. 상태 파일을 바로 갱신한다."""
    news_cfg = cfg.get("news") or {}
    if not news_cfg.get("enabled"):
        return 0
    state = _load(state_path, {})
    if "news" not in state:  # 첫 실행 기록이 없으면 15분 실행에 맡긴다(몰아 보내기 방지)
        return 0
    price = (_load(summary_path, {}) or {}).get("price")
    quiet = al.in_quiet_hours(now_s, cfg.get("quiet_hours_et"))
    msgs, _errors = nw.run(state, now_s, news_cfg, price, None, quiet, fetch)
    for m in msgs:
        send(m)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(msgs)


def loop(until_s, cfg, sleep=time.sleep, now=time.time, **kw):
    interval = max(30, int((cfg.get("news") or {}).get("loop_interval_s", 90)))
    sent = runs = 0
    while now() + 20 < until_s:
        try:
            sent += check_once(int(now()), cfg, **kw)
        except Exception as ex:  # noqa: BLE001
            print(f"뉴스 확인 오류(건너뜀): {ex}")
        runs += 1
        rest = min(interval, until_s - now())
        if rest > 0:
            sleep(rest)
    print(f"뉴스 빠른 확인 {runs}회 · 발송 {sent}건")
    return runs, sent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", type=int, required=True, help="이 시각(epoch 초)까지 반복")
    a = ap.parse_args()
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    loop(a.until, cfg)


if __name__ == "__main__":
    main()
