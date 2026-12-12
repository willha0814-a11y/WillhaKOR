# BTC 스윙 모니터

15분마다 BTC 데이터를 모아 계산하고, 조건에 닿으면 텔레그램으로 알려주는 프로그램입니다.
Claude 분석은 이 프로그램이 만든 `output/summary.md`를 읽어서 판단합니다.

- 데이터: Coinbase BTC-USD 캔들(1H·15분·일봉), Deribit 펀딩·OI·마크·DVOL·옵션 OI, 공포·탐욕 지수
- 계산: 4H 봉·ATR(14)·레벨(4H 고·저점 묶음)·일봉 MA/RSI/박스·펀딩 분위·OI 변화 유형·옵션 벽
- 알림: `alerts.yaml`에 적은 조건 + 자동 경고(펀딩 극단·DVOL 급등·4시간 ±5% 급변·조회 연속 실패)
- 주문은 하지 않습니다. 계정·API 키가 필요 없는 공개 데이터만 읽습니다.

---

## 설치 (처음 한 번, 약 15분)

### 1. GitHub 가입
1. https://github.com/signup 에서 이메일로 가입 (무료 플랜)

### 2. 저장소 만들기
1. 오른쪽 위 **+** → **New repository**
2. Repository name: `btc-swing-monitor`
3. **Public** 선택 (무료 실행 시간이 무제한. 올라가는 것은 시세 데이터뿐이고 자본·포지션 정보는 없습니다)
4. 아래 체크박스는 모두 비워 둔 채 **Create repository**

### 3. 파일 올리기
1. 받은 `btc-swing-monitor.zip`의 압축을 풉니다
2. 새 저장소 화면의 **uploading an existing file** 링크 클릭
3. 압축 푼 폴더 **안의** 항목 전부(monitor, tests, data, output, workflow-copies 폴더와 yaml·txt·md 파일)를 끌어다 놓기
4. 아래 **Commit changes** 클릭

### 4. 자동 실행 파일 2개 만들기
숨김 폴더(.github)는 끌어다 놓기로 안 올라갈 수 있어서 직접 만듭니다.
1. 저장소 첫 화면 **Add file** → **Create new file**
2. 파일 이름 칸에 정확히 `.github/workflows/monitor.yml` 입력
3. 내 PC의 `workflow-copies/monitor.yml`을 메모장으로 열어 전체 복사 → 붙여넣기 → **Commit changes**
4. 같은 방법으로 `.github/workflows/telegram-check.yml` (내용은 `workflow-copies/telegram-check.yml`)

### 5. 텔레그램 봇 만들기
1. 텔레그램에서 **@BotFather** 검색 → 대화 시작 → `/newbot` 입력
2. 봇 이름(아무거나), 봇 아이디(끝이 `bot`, 예: `mybtcmonitor_bot`) 입력
3. BotFather가 주는 **토큰**(예: `123456:ABC-...`)을 복사해 둡니다. 비밀번호처럼 남에게 보여주지 마세요
4. 방금 만든 봇을 검색해 들어가서 **아무 메시지**(예: hi)를 보냅니다

### 6. 비밀값 등록 (토큰은 여기에만 저장)
1. 저장소 **Settings** → 왼쪽 **Secrets and variables** → **Actions** → **New repository secret**
2. Name `TELEGRAM_BOT_TOKEN`, Secret에 5-3의 토큰 → **Add secret**
3. 저장소 **Actions** 탭 → 왼쪽 **Telegram 연결 확인** → **Run workflow**
4. 1분 뒤 실행 기록을 눌러 **check** → **chat id 찾기** 단계를 펼치면 숫자(예: `123456789`)가 보입니다
5. 다시 New repository secret: Name `TELEGRAM_CHAT_ID`, Secret에 그 숫자
6. **Telegram 연결 확인**을 한 번 더 실행 → 텔레그램에 "✅ BTC 모니터 연결 성공"이 오면 완료

### 7. 모니터 시작
1. **Actions** 탭 → **BTC monitor** → **Run workflow** (첫 실행)
2. 1~2분 뒤 초록 체크가 뜨면 성공. 저장소의 `output/summary.md`에 요약이 생깁니다
3. 이후에는 15분마다 자동 실행됩니다. GitHub 예약 실행이 누락되는 일이 있어, 실행이 끝날 때마다 다음 15분 정각 직후 자기 자신을 다시 실행합니다(이어 달리기). 멈추려면 저장소에 `.github/STOP_CHAIN` 파일을 만들고, 다시 시작하려면 그 파일을 지운 뒤 Actions 탭에서 BTC monitor를 수동 실행합니다

---

## 쓰는 법

### 알림 바꾸기
`alerts.yaml` 파일 → 연필 아이콘(Edit) → 수정 → **Commit changes**

```yaml
alerts:
  - id: breakout-43400          # 겹치지 않는 이름
    type: close_4h_above        # 4H 종가가 level 위로 마감하면
    level: 43400
    note: "43.4k 돌파 → 리테스트 롱 검토"
    once: true                  # 한 번 울리면 끝
```

type 종류: `close_4h_above`, `close_4h_below`, `price_above`, `price_below`, `funding_above`, `funding_below`
텔레그램 알림은 `종류 | 시나리오` / `상황` / `할 일` / (진입 관련만) `주문`·`사이즈: 증거금 $ / 5배` 형식입니다.
`kind`(진입 검토·보유 정리·보유 관리·재평가·H3 신호·단기), `situation`(상황), `action`(할 일)을 적으면 그대로 쓰고, 없으면 type·level·note로 만듭니다.
단기(S1, 🔵) 항목에 `announce: true`를 넣으면 다음 모니터 실행(15분 안)에 '🔵 단기 | 새 주문안'(지정가·SL·TP·증거금·유효 시간)을 한 번 바로 보냅니다. 요약 `## 단기 (1H)`에 1H ATR·EMA20·RSI·48시간 스윙 고·저점이 있습니다.
Claude 분석 결과의 "알림" 표를 이 형식으로 옮기면 됩니다. Claude에게 "alerts.yaml로 만들어줘"라고 하면 바로 붙여넣을 수 있게 만들어 줍니다.

### 멈추기 / 다시 켜기
**Actions** 탭 → **BTC monitor** → 오른쪽 **⋯** → **Disable workflow** (다시 켤 때 Enable)

### 문제가 생기면
- 실행이 빨간 X: 실행 기록을 눌러 빨간 단계 내용을 캡처해서 Claude에게 보내 주세요
- "결과 저장" 단계에서 permission 오류: **Settings → Actions → General → Workflow permissions**에서 **Read and write permissions** 선택 후 저장
- 60일 동안 저장소에 변화가 없으면 GitHub가 자동 실행을 끕니다(이 프로그램은 15분마다 기록을 저장하므로 보통 해당 없음)

### 텔레그램 알림 양식과 예고 (`monitor/preview.py`)
모든 알림은 `제목 / 현재: 가격 / 상황 / 할 일 / (주문·사이즈) / (시각 ET)` 순서. 뉴스 속보만 기존 형식.
- ⏳ 예고(무음): 4H 종가 확정형 알림의 레벨을 30분봉 종가가 0.2×ATR 넘게 넘으면 4H 마감 전에 알림. 진입 금지·준비만
  - 대상: 보유 정리(항상) · 진입 검토(탐색 제외) · H3(섀도 제외). 재평가 제외. alerts.yaml `preview: true/false`로 개별 지정 가능
  - 레벨당 1회, 하루 최대 6건(보유 정리는 예외)
- ✖ 예고 종료(무음): 예고 후 4H 종가가 미확정이면. 확정이면 기존 확정 알림(소리)이 감
- 수면 시간(ET 23~07시): 예고·예고 종료는 안 보내고 🌙 밤사이 요약(07시 이후 첫 실행)에 모음. 보유 정리 예고만 소리 있게 발송
- 설정: `config.yaml`의 `preview:` (끄려면 `enabled: false`)

### 보유 현황 30분 알림 (`monitor/position.py`)
진입 검토·단기·H3 알림 중 `plan.entry`가 있는 것이 울리면(= 진입가 도달) 매매 진행 중으로 보고, 30분마다(:00·:30) '📊 보유 현황'을 보낸다.
- 내용: 현재가 · 진입가·보유 시간 · 수익률(가격 % / 레버리지 %) · 대략 $ 손익(qty 있을 때, 수수료·펀딩 제외) · SL·TP까지 남은 거리 · 보유 중 최고/최저
- 종료: SL 도달 · 마지막 TP 도달(TP2, 없으면 TP1) · 14일 경과 → '⏹ 보유 추적 종료'. TP1(TP2 있을 때)은 '🎯 TP1 도달' 후 계속
- 수동 청산: alerts.yaml `position_close: "id"`(또는 "전체") · 알림 없이 들어간 포지션: alerts.yaml `position:`으로 등록
- 지정가 도달 = 체결로 가정(미체결이면 position_close로 끝냄). 수면 시간에는 무음. 설정 `config.yaml`의 `position_report:`

### 뉴스 속보 알림 (`monitor/news.py`)
15분마다 무료 뉴스 피드(CoinDesk·Cointelegraph·The Block·Decrypt·Bitcoin Magazine·Google 뉴스)를 읽고,
시장을 크게 흔들 만한 것만 골라 텔레그램으로 보낸다. API 키·추가 비용 없음.
- 점수 = 제목 키워드(해킹·파산·규제 소송·ETF 승인/거절·금리 결정·정부 매도·대량 청산 등) + 여러 매체 동시 보도 + 1시간 가격 급변
- `config.yaml`의 `news:`에서 조절: 알림이 많으면 `min_score`를 5로, 적으면 3으로. 끄려면 `enabled: false`
- 수면 시간(`quiet_hours_et`)에는 `quiet_min_score`(기본 6) 이상만 발송
- 점수만 확인(발송 안 함): `python -m monitor.news`
- 보낸 뉴스는 `output/summary.md` 알림 칸 '최근 뉴스 속보'에도 남아 정기 분석에서 참고

### Claude 분석용 계산 도구 (`monitor/plan.py`)
인터넷 없이 저장소 파일(`output/summary.json`, `output/bars_4h.json`, `config.yaml`)만 읽습니다.
- `python -m monitor.plan plan 입력.json` — 시나리오별 수량·증거금·청산가·가중 손익비·p1·기준 EV(펀딩 비용 반영)·필터 점검
- `python -m monitor.plan h3` — H3 20일 최고·최저와 최근 신호 / `--side 롱 --entry-time "2026-12-05 15:00" --prev-sl 41000` 이면 트레일링 SL
- `python -m monitor.plan alerts 알림.json` — 형식 검사 후 `alerts.yaml` 덮어쓰기(오류면 파일을 건드리지 않음)
- 규칙 값은 `monitor/calc.py` 맨 위 상수에 모여 있습니다. 테스트: `python -m tests.test_calc`
- `config.yaml`의 `h3_auto_alert: true`로 바꾸면 H3 신호를 모니터가 바로 텔레그램으로 보냅니다(기본 꺼짐)

## 폴더 구조
- `monitor/` 프로그램 코드 (fetch 수집, indicators 계산, alerts 알림, main 실행)
- `config.yaml` 기본 설정, `alerts.yaml` 알림 목록
- `data/` 기록: `snapshots.csv`(15분마다 가격·펀딩·OI·DVOL), `state.json`(알림 상태), `options.json`(옵션 벽)
- `output/summary.md` Claude가 읽는 요약, `summary.json` 같은 내용의 데이터 형식
- `tests/` 인터넷 없이 돌려보는 테스트 (`python -m tests.test_core`)

## S3 실시간 모드·취침 전 점검 (2026-12-06)
- `monitor/s3.py`: ET 08~22시에 1H 봉이 마감될 때 5일(120봉) 돌파를 확인해 '🔵 S3 | 5일 돌파 리테스트' 지정가·SL·TP·증거금(자본 %)을 보냄. 도달·선행 이탈 취소도 알림. 설정은 `config.yaml`의 `s3`
- 매일 22시 첫 실행에 '🌙 취침 전 점검'(미체결 지정가 정리, SL·TP 전체 수량 확인, 분석 메모)
- alerts.yaml 상위 항목 `s3_block`(S3 발송 중지 사유)·`bedtime_note`(점검 메모)는 분석이 씀. 공개 저장소라 자본·금액은 쓰지 않음
