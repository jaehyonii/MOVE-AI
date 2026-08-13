# 세션 인계 문서

작성: 2026-08-13 · 다음 세션이 이 파일 + `CLAUDE.md` + `ROADMAP.md` 만 읽고
이어서 작업할 수 있도록 쓴다.

- `CLAUDE.md` — 절대 원칙, 확정된 아키텍처 결정, 완료 항목. **먼저 읽는다.**
- `ROADMAP.md` — 원래 계획. Phase 0 표는 낡았다(v0.2 초기 기준).
- 이 파일 — 지금 어디까지 왔고, 무엇이 열려 있고, 왜 그렇게 정했는가.

---

## 1. 한 줄 요약

완성차 해상운송(PCTC) 교란 진단 챗봇. 뉴스에서 감지한 사건이 우리 항차·화물·
납기에 어떻게 닿는지 **온톨로지 쿼리로 판정**하고, LLM은 감지와 서술만 한다.
질의응답·뉴스수집·LLM추출·향후전망까지 동작하며, 실행은 `python ask.py`.

---

## 2. 지금 돌아가는 것

### 실행

구현은 전부 `chatbot/` 아래에 있다. 저장소 루트에는 문서와 `.env` 만 있다.

```powershell
cd c:\Users\kk200\moveai
$env:PCTC_AS_OF = "2026-08-13T09:00:00"   # 아래 4-A 참조. 없으면 향후전망이 0건
.\.venv\Scripts\python.exe chatbot\ask.py  # 대화형 (기본 사용 방식)
```

어느 디렉터리에서 실행해도 된다. 파일 경로는 `chatbot/paths.py` 가
`__file__` 기준으로 잡으므로 로그·산출물은 항상 `chatbot/` 아래에 쌓인다.

| 명령 | 용도 |
|---|---|
| `python chatbot\ask.py` | 대화형 챗봇. `/help` `/templates` `/events` `/save` `/quit` |
| `python chatbot\ask.py "질문"` | 단발 질문 |
| `python chatbot\ask.py --demo` | 골든셋 20문 일괄 + 라우팅 채점 |
| `python chatbot\ask.py --no-llm` | 키워드 폴백만 (자격증명 없이) |
| `python chatbot\collect.py` | GDELT 뉴스 수집 → `chatbot/data/articles/` |
| `python chatbot\ingest.py` | 수집 기사 → LLM 추출 → 사건 인스턴스 승격 |

### HTTP 서비스

```powershell
cd chatbot
..\.venv\Scripts\python.exe -m uvicorn api.main:app --port 8000
```

| 엔드포인트 | 답하는 것 |
|---|---|
| `GET /health` | 트리플 수, 템플릿 수, 기준 시각, **라우팅이 LLM인지 폴백인지** |
| `GET /templates` | 답할 수 있는 질문 유형 (CLI `/help` 와 같은 원천) |
| `GET /events` | 지금 그래프에 있는 사건 |
| `POST /ask` | `{question, use_llm?, model?}` → 판정 + 행 + 마크다운 |
| `GET /docs` | OpenAPI UI |

`POST /ask` 는 **실패해도 200** 이다. 라우팅 실패·매핑 실패·범위 밖 판정은
정상 동작이고 각각 `failure.kind` 로 이름이 붙는다. HTTP 오류로 바꾸면
'서버가 고장났다'와 '답할 수 없는 질문이다'가 한 덩어리가 되어, 커버리지
로그가 가리키는 확장 대상을 읽을 수 없게 된다. 0건은 실패가 아니라
`ok=true, row_count=0` 이며 `note` 에 전제가 함께 온다.

### 컨테이너

```powershell
cd chatbot
$env:GOOGLE_ADC_FILE = "$env:APPDATA\gcloud\application_default_credentials.json"
docker compose up --build
```

`GOOGLE_ADC_FILE` 을 안 잡으면 Docker 가 그 자리에 빈 디렉터리를 만들어
마운트하고, 증상은 "인증 실패"가 아니라 "파일이 디렉터리다"로 나온다.
`GOOGLE_CLOUD_PROJECT` 등은 저장소 루트 `.env` 에서 `env_file` 로 들어간다
(이미지에는 굽지 않는다). 워커는 1개다 — 늘리면 그래프 사본이 늘고
커버리지 로그에 여러 프로세스가 동시에 append 한다.

### Cloud Run 배포

```powershell
.\deploy\deploy.ps1 -ProjectId <프로젝트> -Region us-central1 -Service chatbot
```

`-Service` 는 `both`(기본) / `chatbot` / `web`. web 은 Next.js 코드가
들어온 뒤에야 배포된다(§4-H).

`-Region`(Cloud Run)과 `-VertexLocation`(모델 호출)은 **다른 축이다.**
`KNOWN_MODELS` 는 us-central1 에서 실호출로 확인한 목록이라, Cloud Run 을
서울로 옮겨도 Vertex 는 us-central1 로 둔다. 섞으면 "list_models 에 뜨는데
404" 로 나온다.

**`.ps1` 은 UTF-8 BOM 이 있어야 한다.** PowerShell 5.1 은 BOM 없는 파일을
ANSI 로 읽어 한글 주석이 깨지고, 증상은 인코딩이 아니라
`Missing ')' in function parameter list` 같은 엉뚱한 파서 오류로 나온다.
같은 이유로 `$ErrorActionPreference='Stop'` 아래에서는 네이티브 명령의
stderr 가 `2>$null` 을 써도 스크립트를 죽인다 — 존재 확인은 `Test-Exists`
처럼 `$LASTEXITCODE` 만 보고 판단한다. 둘 다 이 배포에서 실제로 겪었다.

```
브라우저 --(공개)--> web --(ID 토큰)--> chatbot --> Vertex AI
                                          |
                                          +--> GCS (커버리지 로그)
```

| 결정 | 이유 |
|---|---|
| chatbot 은 `--no-allow-unauthenticated` | 공개면 누구나 `/ask` 를 호출하고, 그건 남이 우리 Vertex 비용을 쓰는 것이다 |
| 브라우저는 chatbot 을 직접 안 부른다 | 그러려면 chatbot 이 공개여야 한다. `web/app/api/ask/route.ts` 가 프록시한다 |
| 서비스 계정 2개 | 기본 Compute SA 를 쓰면 web 도 Vertex·GCS 에 닿는다. web 은 chatbot 호출 권한만 있으면 된다 |
| `--min-instances 1` | 0 으로 내려가면 콜드 스타트마다 그래프를 다시 빌드한다 |
| 로그는 GCS 로 | 아래 §4-G |

ADC 파일 마운트는 **로컬 전용**이다. Cloud Run 에서는 런타임 서비스 계정이
대신하므로 `GOOGLE_ADC_FILE` 이 필요 없다(대신 그 SA 에 `roles/aiplatform.user`).

#### 실배포 확인 (2026-08-13)

`project-7ce2326e-286d-42ad-936` / us-central1 에 chatbot 배포·검증 완료.

```powershell
python deploy\smoke.py https://pctc-chatbot-x6qt3kvraq-uc.a.run.app
```

스모크 8종 전부 통과. 로컬에서 통과한 것을 다시 세는 게 아니라
**배포에서만 달라지는 것**을 본다:

| 검사 | 결과 |
|---|---|
| 토큰 없이는 거부 | HTTP 403 |
| PORT 바인딩 + 그래프 빌드 | 1082 트리플 / 템플릿 13종 |
| Vertex 자격증명 (ADC 파일 없이 런타임 SA 로) | 성공 |
| 로그 sink 가 GCS | `gs://...-pctc-eval/eval` |
| LLM 라우팅 (폴백 아님) | 1581ms |
| 우회 권고 거절 | `advisory`, 0행 |
| 미매칭이 이름 붙은 실패로 | `unmatched` |

로그 왕복도 확인했다 — 배포된 서비스가 '파나마 운하' 미매칭을 GCS 에 쓰고
`PCTC_LOG_BUCKET` 을 설정한 로컬 `chatbot/logs.py` 가 그걸 읽어냈다.
이 왕복이 되어야 커버리지 지표가 배포 후에도 살아 있는 것이다.

배포에서 밟은 함정 하나 더: `gcloud run deploy --source` 는 **Compute 기본
서비스 계정**으로 빌드하는데, 최근 만든 프로젝트에서는 이 계정에 기본 역할이
없다. 증상이 권한 이야기가 아니라 `could not resolve source` 로 나온다.
스크립트가 `roles/cloudbuild.builds.builder` 를 부여한다.

### 검증 스위트 — 전부 green (2026-08-13 확인)

| 스크립트 | 결과 |
|---|---|
| `chatbot/build_ontology.py` | 통과 · 클래스 64 / 객체속성 51 / 데이터속성 111 / 1788 트리플 |
| `chatbot/run_cq.py` | 통과 · B4 과탐지 v0.1 2건 → v0.2 1건 |
| `chatbot/run_vertical_slice.py` | 전 구간 통과 (검사 8종) |
| `chatbot/run_extraction_check.py` | 17/17 |
| `chatbot/run_template_check.py` | 25/25 (음성 대조군 4종 포함) |
| `chatbot/ask.py --demo` | 라우팅 **30/30** (LLM 30건 / 폴백 0건) |

`--no-llm` 폴백 경로는 26/30 이 정상이다. 키워드 폴백은 범위 판정(scope)과
지연·약관 템플릿을 못 고른다 — **일부러 못 하게 뒀다**(§5-C).

### 템플릿 23종

| 키 | 답하는 것 | 파라미터 |
|---|---|---|
| `EXPOSURE_BY_CHOKEPOINT` | 요충지 막히면 걸리는 항차 | Chokepoint |
| `IMPACT_PATH_BY_EVENT` | 사건 → 화물 → 수요지 파급 범위 | DisruptionEvent |
| `DELAY_BY_EVENT` | 지연 하한선 + 수정 ETA | DisruptionEvent |
| `CONTRACT_RISK_BY_EVENT` | 걸리는 B/L 약관 조항 + 원문 발췌 | DisruptionEvent |
| `OUTLOOK_BY_VOYAGE` | 이 항차에 **앞으로** 닿는 사건 | Voyage |
| `FLEET_OUTLOOK` | 선대 전체에 **앞으로** 닿는 사건 | 없음 |
| `EVENT_SUMMARY` | 사건 개요 | DisruptionEvent |
| `EVIDENCE_BY_EVENT` | 근거 기사·출처 | DisruptionEvent |
| `ROUTES_BY_CHOKEPOINT` | 요충지를 지나는 항로 | Chokepoint |
| `PORTCALLS_BY_VOYAGE` | 기항 일정 | Voyage |
| `CARGO_BY_VOYAGE` | 실린 화물과 수요지 | Voyage |
| `CHOKEPOINTS_BY_DESTINATION` | 수요지 물량이 지나는 요충지 | DemandPoint |
| `ACTIVE_EVENTS` | 사건 전체 목록 | 없음 |

위 13종은 전부 **사건이 자산에 닿는가**를 본다. 아래 10종은 v0.4 스키마로
열린 것들로, **사건이 없어도 성립하는 질문**을 받는다(CQ 마스터 리스트 L~R군).

| 키 | 답하는 것 | 파라미터 |
|---|---|---|
| `VESSEL_PORT_FIT` | 항만 흘수 제약 대비 선박 제원 | Port |
| `CHOKEPOINT_TRANSIT_FIT` | 요충지 통항 제약 대비 선박 제원 | Chokepoint |
| `CARGO_PORT_RESTRICTION` | 화물 범주 취급 제한에 걸리는 기항 | 없음 |
| `CARGO_BUFFER_BY_VOYAGE` | 요구 도착일 대비 여유(일) | Voyage |
| `COMPLIANCE_BY_VOYAGE` | 기항지에 적용되는 규제(ECA·EU ETS) | Voyage |
| `BERTH_SLOTS_BY_PORT` | 선석 슬롯 현황과 슬롯 간격 | Port |
| `CUSTOMER_BOOKINGS` | 고객사 선적 건과 진행 항차 | Customer |
| `NOTIFICATION_HISTORY` | 고객사 통지 이력과 승인 상태 | Customer |
| `PLAN_VS_ACTUAL_BY_VOYAGE` | 기항별 계획 대비 실제 편차 | Voyage |
| `ASSESSMENT_ACCURACY` | 과거 노출 판정 vs 실제 | 없음 |

**여기서 경계가 좁아지지는 않는다. 다만 새는 자리가 하나 는다.**
"이 항만에 들어갈 수 있는 배"는 사실 조회이고 "그러니 이 배를 보내라"는
권고다. "다음 가용 슬롯"도 마찬가지다. 그래서 판정 컬럼은 적합/초과 두 값에
묶어 두고 순위·추천을 만들지 않으며, 각 템플릿 `note` 에 그 선을 적었다.

`CHOKEPOINT_TRANSIT_FIT` 은 제약값이 없는 요충지를 OPTIONAL 로 받아
**'제약 미등록'** 을 세 번째 값으로 낸다. 필수 패턴으로 두면 그런 요충지가
통째로 0건이 되는데, 그건 '통과 가능'과 구분되지 않는다(§5-B 계열의 침묵).

### 데이터 — 전부 합성이다

선단 오버레이 포함 4척 / 4항차 / 15기항 / 화물 5건 / 항로 2개 / 사건 4건 /
약관 조항 15. v0.4 로 늘어난 것: 고객사 2, 선적 건 5, 터미널 2, 선석 슬롯 2,
규제 2, 노출 판정 이력 3, 통지 2, 완료 항차 1(0121E — 계획 대비 실제가
기록된 유일한 항차라 `PLAN_VS_ACTUAL_BY_VOYAGE`/`ASSESSMENT_ACCURACY` 의
근거가 된다).
선박명·IMO·시각 전부 지어낸 값이며 **실제 현대글로비스 운항 정보가 아니다.**
사용자가 "실데이터는 얻을 수 없으니 가짜로 충분하다"고 확인했다.

규모가 작은 것은 의도다. 판별력(수에즈 사건에 0138E는 걸리고 0142E는 안 걸린다)이
목적이지 규모감이 아니다. 100척을 지어내면 검증 시나리오가 노이즈에 묻힌다.

정의 위치: `build_ontology.INSTANCES`(베이스) + `scenarios/glovis_fleet.py`(선단
오버레이) + `scenarios/fake_events.py`(사건 오버레이). 세 곳 모두 선언 형식이
`(개체명, 클래스, 속성dict)` 로 같아서, 실데이터가 생기면 변환기만 쓰면 된다.

---

## 3. 절대 지켜야 하는 선 (재논의 금지 — 근거는 CLAUDE.md)

1. **판정은 온톨로지가 한다.** LLM 출력이 판정처럼 보이는 자리에는 반드시
   SPARQL 검증 게이트가 있다.
2. **서비스 경계는 진단까지.** 대체 항만·우회 권고 로직은 만들지 않는다.
3. **지연은 하한선만.** 분포·기대값·확률 없음. 답변에 하한선임을 항상 명시.
4. **'앞으로'는 계산 가능한 것만.** 이미 그래프에 있는 사건 × 아직 안 지난
   통과 지점. 미발생 사건의 확률·위험점수는 advisory 로 돌려보낸다.
5. **LLM은 URI를 만들지 않는다.** 표기(alias)만 뽑고 매핑은 SPARQL 역조회.
6. **LLM 접속은 Vertex AI 하나뿐.** AI Studio 경로는 전부 제거됨(사용자 지시).
7. **자동 송부 금지.** 메일·보고서는 초안까지.

---

## 4. 지금 열려 있는 것

### A. 알려진 함정 — 합성 데이터의 시각축

데이터가 2026-07~08 에 고정돼 있다. 실제 시계가 그 축을 지나면
`OUTLOOK_*` 템플릿이 **항상 0건**이 된다. 데이터를 미래로 밀지 말고
`PCTC_AS_OF` 환경변수로 기준 시각을 옮긴다 — 데이터를 고치면 `run_cq.py` B4
비교와 다른 골든셋 기대값까지 흔들린다.

### B. 바로 다음 후보 — `EVENTS_BY_LOCATION` (권장)

**측정으로 찾았다.** 사용자가 "수에즈 운하의 현재 상황 알려줘"를 물었고
`unmatched` 로 실패했다. 원인은 이름이 아니라 **클래스 불일치**다:

```
'수에즈 운하' → DisruptionEvent 로 조회  실패
              → Chokepoint      로 조회  성공 (SUEZ)
```

라우터가 "현재 상황"을 보고 `EVENT_SUMMARY`(DisruptionEvent 요구)를 골랐는데,
**지점을 지목해 그 지점의 사건을 묻는 템플릿이 없다.** 요충지를 받는 템플릿
둘은 각각 '우리 배 노출'과 '지나는 항로'를 답하지 사건을 답하지 않는다.

- 조인은 `?event pctc:affects ?geo` 한 줄. 해역→요충지 UNION 도 재사용 가능
  (`_outlook_sparql()` 참고).
- 부수 효과: 이 실패가 지금 `eval/unmatched_alias.jsonl` 에 쌓여 있는데,
  그 로그는 "온톨로지에 없는 개체" 목록이다. 수에즈는 있으므로 **로그가
  잘못된 이야기를 하고 있다.** 템플릿을 만들면 자연히 해소된다.
- ✗ 하지 말 것: 매핑 실패 시 다른 클래스로 재시도. "표기를 못 찾음"과
  "템플릿을 잘못 고름"이 한 덩어리가 되어 커버리지 지표가 죽는다.

### C. 그 다음 후보 — 집계 템플릿

`eval/unsupported_questions.jsonl` 이 가리키는 1순위. "총 몇 척", "총 적재능력"
같은 합계·평균·비교. 지금은 `unsupported` 로 정직하게 거절한다.

### D. 미구현 게이트

| 게이트 | 내용 | 상태 |
|---|---|---|
| E1 인스턴스 실재 | 표기 → URI | ✅ |
| E2 제약 만족 | 경로위기 ↔ 요충지 (E2b 포함) | ✅ |
| A3 복수 출처 | 독립 출처 2개 미만이면 확신 낮춤 | ❌ |
| E5 확신 표기 | 모든 수치에 확정/추정 구분 | 부분 (답변 렌더러가 표기만) |

### E. ROADMAP 잔여

5번 노출도 결합 위기등급 · 7번 자유 SPARQL 생성(**의도적으로 마지막**) ·
8번 메일 초안 + 승인 큐(테이블 하나로: `email_drafts`, status 필드).

### F. 판단 보류된 것 (사용자 결정 필요)

- 베이스 `ROUTE_FEA1` 에 바브엘만데브 구간 추가 → CQ 기준 시나리오를 건드린다.
- 해역→요충지 조인을 `EXPOSURE_BY_CHOKEPOINT` / `IMPACT_PATH_BY_EVENT` 로
  확대 (지금은 `DELAY_BY_EVENT` 와 `OUTLOOK_*` 에만 있다) → 도메인 판단.

### G. 커버리지 로그가 Cloud Run 에서 사라지는 문제 — 해결됨

컨테이너 파일시스템은 인메모리이고 인스턴스가 여러 개면 각자 따로 쓴다.
그런데 **에러가 나지 않는다** — 지표가 조용히 0줄이 되고 '확장할 개체가
없다'는 잘못된 이야기를 하게 된다. 이 프로젝트에서 로그가 곧 다음 할 일
목록이므로(§5-D) 배포하면서 가장 먼저 깨졌을 자리다.

`chatbot/logsink.py` 가 `PCTC_LOG_BUCKET` 유무로 로컬 파일과 GCS 를 가른다.
GCS 객체는 이어붙일 수 없어서 **레코드 하나를 객체 하나로** 쓴다
(`eval/<로그이름>/<날짜>/<시각>-<난수>.json`). 한 객체를 읽어 다시 쓰면
인스턴스 둘이 서로의 줄을 덮어쓰고, 그 손실 역시 조용하다.

쓰기 실패는 **예외로 올린다.** 답변 하나를 잃더라도 그게 낫다 — 권한이
틀렸을 때 삼키면 미매칭마다 조용히 유실된다. 어디에 쌓이는지는
`/health` 의 `log_sink` 에 뜬다.

읽는 경로도 같이 만들었다(`python chatbot/logs.py`). 쌓기만 하고 읽을 수
없으면 로그가 아니라 쓰레기다. 빈도순으로 낸다 — 다음에 뭘 만들지를
감이 아니라 횟수로 정하기 위해서다.

### H-완료. web (Next.js) — 배포됨

`glovis-risk-copilot/` 를 `web/` 으로 옮기고 Cloud Run 에 배포했다.
공개 URL: `https://pctc-web-x6qt3kvraq-uc.a.run.app`

**받은 코드는 Cloud Run 용이 아니었다.** `vinext`(Cloudflare Workers)
+ `.openai/hosting.json` 으로 OpenAI Sites 스타터였다. `next build` 가 아니라
Workers 번들을 만들고 진입점이 `worker/index.ts` 라, Dockerfile 의 전제
(npm + standalone + `node server.js`)가 전부 어긋났다. 사용자 결정에 따라
표준 Next.js 16 + `output: "standalone"` 으로 갈아끼웠다
(vinext/Cloudflare/D1/drizzle/OpenAI 인증 헬퍼 제거).

**UI 는 전부 목업이었고, 지표 절반이 백엔드에 근거가 없었다.** 종합 위기
지수 86/100, 신뢰도 92%, ETA +3~6일, "즉시 검토 필요" — 우리 API 는 이 중
무엇도 만들지 않는다(위험 점수·확률은 산출하지 않고, 지연은 하한선만,
확신은 confirmed/estimated 두 값). 화면에 남겨두면 프런트가 지어내야 하므로
걷어내고 API 가 실제로 주는 것으로 바꿨다: 조회 항목, 결과 건수, 라우팅
출처·확신, 최소 지연, 확신 표기, 계산의 전제(note).

**배포에서만 드러났을 버그를 로컬에서 잡았다.** `lib/chatbot.ts` 가
`process.env.CHATBOT_URL` 을 모듈 최상단에서 읽고 있었다. 번들 시점 값이
상수로 굳는데 Cloud Run 의 `--set-env-vars` 는 런타임 주입이라, 컨테이너
안에서 기본값 `http://127.0.0.1:8000` 으로 나가 전 요청이 `fetch failed` 로
죽는다. 그 메시지는 설정 문제라는 걸 전혀 알려주지 않는다. 호출 시점 읽기로
바꾸고, 실패 메시지에 대상 URL 을 실었다.

`deploy/smoke_web.py` 가 배포에서만 달라지는 것을 본다 — 런타임 env 주입,
메타데이터 서버 ID 토큰, chatbot URL 이 브라우저로 새지 않는지, 걷어낸
목업 지표가 정말 없는지. 실측 전 항목 통과.

### H-기존(참고). web 뼈대 시절 메모

`web/` 에 Dockerfile·프록시 라우트·chatbot 클라이언트만 있고 **실제 UI
코드는 아직 없다**(사용자가 붙여넣을 예정). 코드가 들어오면 확인할 것:

- `next.config.js` 에 `output: 'standalone'` — 없으면 Dockerfile 의
  마지막 COPY 가 실패한다.
- 패키지 매니저가 npm 이 맞는지 (pnpm/yarn 이면 install 단계를 바꾼다).
- `@/lib/chatbot` 경로 별칭이 `tsconfig.json` 에 있는지.
- App Router 가 아니면 `app/api/ask/route.ts` 대신 `pages/api/ask.ts` 로 옮긴다.

---

## 5. 이 프로젝트에서 반복해서 드러난 것 — 다음 세션이 알아야 할 교훈

### A. 가장 위험한 실패는 '엉뚱한 질문에 대한 맞는 답'이다

틀린 답은 검증에서 걸리지만 이건 통과해 버린다. 실제로 세 번 겪었다:

1. "수에즈 대신 어디로 우회해야 해?" → 수에즈 경유 **항로 목록**이 나갔다
   (confidence medium). 권고 안 한다는 원칙이 로직엔 있는데 **출력 단에서
   새고 있었다.** → `scope` 4값 도입.
2. "오늘 서울 날씨 어때?" → `ACTIVE_EVENTS` 결과를 아는 얼굴로 냈다.
   → 낮은 확신은 표 **위에** 경고로 띄운다(아래 각주면 표를 답으로 읽은 뒤 본다).
3. 향후 전망 0건이 "안전"으로 읽히는 문제 → `TemplateDef.note` 를 만들어
   **0건일 때도** 전제를 낸다.

### B. 조용한 실패를 세 번 만들었다 — 전부 "성공처럼 보이는 출력"이었다

1. `except: pass` — LLM 라우팅이 100% 실패하는데 요약은 "10/10"을 찍었다.
2. 부분 폴백 — 16/20만 LLM인데 경고가 없었다(`if not by_llm` 조건 탓).
3. advisory 누출 — 위 A-1.

교훈: **폴백은 설계된 동작이지만 조용해서는 안 된다.** 이유를
`fallback_reason` 에 실어 올리고 요약에 찍는다.

### C. 키워드 폴백을 일부러 멍청하게 유지한다

동의어 사전이나 형태소 분석이 붙으면 의도 분류 로직이 두 벌이 되고, 어느 쪽이
틀렸는지 구분할 수 없어진다. 규칙은 '정규식 하나 → 템플릿 하나'까지만.
폴백이 scope 를 못 판정하는 것도 **의도적으로 드러낸 것**이다(기본값
`answerable` 로 둬서 방어선이 없다는 사실이 보이게).

### D. 로그가 곧 다음 할 일 목록이다

| 파일 | 뜻하는 것 | 현재 |
|---|---|---|
| `eval/unmatched_alias.jsonl` | 온톨로지에 **없는 개체** | 11줄 |
| `eval/unsupported_questions.jsonl` | **없는 템플릿** | 2줄 |
| `eval/rejected_events.jsonl` | 추출됐으나 승격 실패 | 39줄 |

`irrelevant` 질문은 일부러 로그에 안 쌓는다 — 섞이면 후보 목록을 빈도순으로
못 읽는다. 실제로 이 로그들이 온톨로지 확장을 두 번 이끌었다(부산항 파업
축약형 → `hasAlias` domain 제거 / 홍해·호르무즈 → `containsChokepoint` 신설).

### E. 테스트 스위트가 못 찾는 것을 '측정'이 찾는다

골든셋 14문은 전부 범위 안 질문이라 advisory 누출을 못 잡았다. 질문 16개로
커버리지를 따로 재보니 바로 나왔다. 챗봇으로 바꾸자마자 범위 밖 질문 문제가
드러난 것도 같은 패턴이다. **새 기능을 붙이면 골든셋 밖에서 한 번 재본다.**

### F. 음성 대조군 없는 검사는 검사가 아니다

`run_extraction_check.py` 는 위반을 직접 주입해 게이트가 무는지까지 본다.
`run_vertical_slice.py` 의 향후전망 검사도 양성·음성 동시 확인이다
(0142E는 잡히고 0138E는 빠지되, 사건을 직접 물으면 0138E가 그대로 나온다).

---

## 6. 코드 지도

모두 `chatbot/` 아래 경로다.

```
paths.py                모든 파일 경로의 기준점 (__file__ 앵커)
logsink.py              커버리지 로그 sink (로컬 파일 | GCS). 실패는 예외로 올린다
logs.py                 로그 조회 CLI. 빈도순 = 다음 할 일 우선순위
ask.py                  진입점. 대화형 챗봇 + --demo 골든셋 20문
collect.py / ingest.py  뉴스 수집 / 추출·승격 배치

api/       main.py       FastAPI 앱 (배선·직렬화만)
           schemas.py    요청·응답 모델. CLI 가 보여주는 것을 JSON 도 전부 보여준다

llm/       client.py     Vertex AI 호출 (여기만 벤더 의존)
           skills.py     라우팅 스킬 스펙 + 시스템 프롬프트 (enum 은 registry 에서 런타임)
           extraction.py 추출 스킬 스펙 (enum 은 온톨로지에서 런타임)
           models.py     Pydantic 검증 (RouteDecision, ExtractionResult)
router/    dispatch.py   고정 DAG: 라우팅→매핑→검증→실행. scope 처리도 여기
           keyword.py    자격증명 없을 때의 결정적 폴백
mapper/    resolve.py    hasAlias 역조회 + 미매칭 로그
templates/ registry.py   템플릿 13종 + 파라미터 화이트리스트 검증
           derive.py     결정론적 후처리(시각 산술). LLM 접근 금지 구역
gates/     validate.py   E1 / E2 / E2b
reporter/  answer.py     결과 → 마크다운 (판정 금지 구역)
           render.py     보고서
extractor/ promote.py    E1/E2 사전차단 + 결정적 URI 명명(중복 억제)
scenarios/ glovis_fleet.py, fake_events.py   오버레이 (베이스 불변)
build_ontology.py       OWL 스키마 + 인스턴스 → TTL. 스키마 변경은 반드시 여기서
```

**금지 구역 세 곳**: `templates/derive.py`, `reporter/answer.py`, `api/main.py` 에
조건 분기로 위험도를 매기거나 "따라서 ○○해야 한다"를 쓰는 코드가 생기면,
판정과 권고가 서술·전송 계층으로 샌 것이다. `api/` 는 응답을 골라 담는
자리도 아니다 — 경고를 빼고 표만 내보내는 것이 곧 판정을 바꾸는 일이다.

**`pctc-ontology.ttl` 을 손으로 고치지 않는다.** 항상 `build_ontology.py` 재실행.

저장소 루트의 나머지:

```
web/       Dockerfile          Next.js standalone 빌드 (전제는 §4-H)
           lib/chatbot.ts      ID 토큰 붙여 chatbot 호출 — 서버 전용
           app/api/ask/route.ts 브라우저 -> web -> chatbot 프록시
deploy/    deploy.ps1          Cloud Run 배포 (서비스 2개 + IAM + 로그 버킷)
```

`lib/chatbot.ts` 를 클라이언트 컴포넌트에서 임포트하지 않는다. ID 토큰이
브라우저로 나가면 chatbot 을 비공개로 둔 의미가 없다.

---

## 7. 환경

```
.env                    GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION (git 제외)
gcloud auth application-default login    선행 필요
.venv\Scripts\python.exe                 rdflib 7.6.0, google-genai, pydantic v2
```

자격증명이 없으면 자동으로 키워드 폴백으로 내려가고 stderr 로 알린다.
답변마다 `> 라우터 llm` / `> 라우터 keyword` 로 어느 경로였는지 표시된다.

**모델 후보는 실제 호출로 검증한 것만 `KNOWN_MODELS` 에 넣는다.**
`list_models()` 에 떠도 404 나는 경우를 실제로 겪었다. 현재: `gemini-2.5-flash`,
`gemini-2.5-flash-lite` (Vertex us-central1 확인).
