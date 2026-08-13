# SPARQL 템플릿 매핑표 (v0.4)

104개 CQ를 **28개 템플릿**으로 통합한 표.

## 왜 템플릿으로 묶는가

CQ 104개를 개별 쿼리로 구현하면 유지보수가 불가능해진다. 실제로는 패턴이 크게 겹친다.
예를 들어 아래 셋은 전부 `대상 엔티티 + 기간 → 항차 목록` 구조이고 파라미터만 다르다.

- H2 특정 항만 입항 예정 항차
- H4 특정 요충지 통과 예정 항차
- H6 특정 수요지向 다음 도착 물량

LLM 라우팅 관점에서도 **104개 중 고르기보다 28개 중 고르는 편이 훨씬 정확하다.**
파라미터 조합으로 실제 답변 가능한 질문은 수백 개가 된다.

---

## 템플릿 목록

### 그룹 1: 조회형 (Retrieval)

| # | 템플릿 ID | 파라미터 | 흡수 CQ | 반환 |
|---|---|---|---|---|
| T01 | `entity_lookup` | entity_type, identifier | L1, L6, O1, P1, P5, Q1, R3 | 단일 개체 속성 |
| T02 | `voyages_by_target_period` | target_uri, target_kind, from, to | H2, H4, H6, L4, O3, M7 | 항차 목록 |
| T03 | `voyage_detail` | voyage_id | H1, H3, B5, M1 | 항차 + 기항 + 화물 |
| T04 | `cargo_by_scope` | scope_type, scope_uri | B6, H5, H8, M1, M3 | 화물 목록 |
| T05 | `active_status_list` | status, entity_type | H1, Q2, Q6 | 상태 기준 목록 |
| T06 | `entity_search_by_alias` | text | A1, R2 | 매칭 개체 또는 미매칭 |

### 그룹 2: 노출 진단 (핵심 차별성)

| # | 템플릿 ID | 파라미터 | 흡수 CQ | 반환 |
|---|---|---|---|---|
| T07 | `chokepoint_to_routes` | chokepoint_uri | B1, P3, P4 | 항로 목록 |
| T08 | `event_exposure` | event_uri, level_filter | B3, B4, D1 | 노출 항차 + 등급 |
| T09 | `exposure_full_path` | event_uri | B1~B6 관통, FULL | 사건→수요지 전 경로 |
| T10 | `exposure_by_scenario` | event_uri, scenario | K1, G2 | 시나리오별 추가 노출 |
| T11 | `hypothetical_disruption` | target_uri, from, to | K2, K3 | 조건부 노출 |
| T12 | `reverse_exposure` | destination_uri | B7, P6 | 수요지→요충지 역경로 |
| T13 | `cascade_delay` | voyage_id, delay_days | B5, O4 | 후속 기항 + 슬롯 |

### 그룹 3: 제약 판정 (온톨로지가 가장 강한 영역)

| # | 템플릿 ID | 파라미터 | 흡수 CQ | 반환 |
|---|---|---|---|---|
| T14 | `constraint_check_vessel_port` | vessel_uri, port_uri | L2 | 적합/부적합 + 위반 항목 |
| T15 | `constraint_check_vessel_chokepoint` | vessel_uri, chokepoint_uri | L3 | 적합/부적합 |
| T16 | `constraint_check_cargo_port` | cargo_uri 또는 scope | M2 | 취급 제한 충돌 |
| T17 | `compliance_check` | voyage_uri | N1, N2, N3, N7 | 적용 규제 + 제재 여부 |
| T18 | `schema_violation_check` | rule_id | E1, E2, R4 | 위반 인스턴스 |

### 그룹 4: 집계·비교

| # | 템플릿 ID | 파라미터 | 흡수 CQ | 반환 |
|---|---|---|---|---|
| T19 | `aggregate_by_dimension` | dimension, metric, filter | J1, J3, J5, J6, M5, R6 | 집계 순위 |
| T20 | `time_series` | dimension, metric, from, to, bucket | J2, O2, L5 | 시계열 |
| T21 | `period_comparison` | metric, period_a, period_b | J4, G1 | 델타 |
| T22 | `plan_vs_actual` | scope, from, to | I1, I2, I7, L8, O6, R7 | 편차 분포 |

### 그룹 5: 이력

| # | 템플릿 ID | 파라미터 | 흡수 CQ | 반환 |
|---|---|---|---|---|
| T23 | `event_history` | target_uri, from, to | I5, O2, J5 | 사건 이력 |
| T24 | `assessment_history` | filter, from, to | I3, I4, I7 | 판정 이력 + 정확도 |
| T25 | `notification_history` | customer_uri, from, to | I6, Q4, G5 | 통지 이력 |

### 그룹 6: 산출물

| # | 템플릿 ID | 파라미터 | 흡수 CQ | 반환 |
|---|---|---|---|---|
| T26 | `daily_brief_bundle` | date | F1, F2, G1 | 브리프 구성 데이터 |
| T27 | `recipient_scoped_exposure` | recipient_uri, event_uri | F3, F4 | 수신자 허용 범위 |
| T28 | `data_quality_report` | — | R1, R3, R4, R5, R6 | 품질 지표 묶음 |

---

## CQ → 템플릿 역방향 인덱스

| CQ군 | 개수 | 사용 템플릿 |
|---|---|---|
| A 탐지·매핑 | 7 | T06, T18, T23 |
| B 노출 식별 | 7 | T07, T08, T09, T12, T13 |
| C 2차 전파 | 4 | T09, T11 (미구현) |
| D 정량화 | 5 | T08, T19 |
| E 검증 | 5 | T18, T28 |
| F 산출물 | 5 | T26, T27 |
| G 델타 | 1 | T21 |
| H 현황 | 7 | T01~T05 |
| I 이력·성과 | 7 | T22, T23, T24, T25 |
| J 집계 | 6 | T19, T20, T21 |
| K 조건부 | 3 | T10, T11 |
| L 선박 | 8 | T01, T14, T15, T22 |
| M 화물 | 7 | T04, T16, T19 |
| N 규제 | 7 | T17, T23 |
| O 항만 | 6 | T01, T13, T19, T20, T22 |
| P 네트워크 | 6 | T01, T07, T12, T19 |
| Q 알림 | 6 | T01, T05, T25 |
| R 품질 | 7 | T06, T18, T28 |

---

## 파라미터 사전

LLM이 채워야 할 슬롯. 값 공간을 온톨로지에서 동적으로 뽑아 프롬프트에 주입한다.

| 파라미터 | 값 공간 | 출처 |
|---|---|---|
| `target_kind` | port \| chokepoint \| route \| destination \| customer | 고정 |
| `entity_type` | 63개 클래스명 | `CLASSES` 자동 생성 |
| `status` | planned \| active \| completed \| cancelled | `VOYAGE_STATUSES` |
| `level_filter` | confirmed \| probable \| marginal \| all | `EXPOSURE_LEVELS` |
| `scenario` | optimistic \| base \| pessimistic | 고정 |
| `dimension` | chokepoint \| route \| lane \| customer \| cargo_category \| port | 고정 |
| `metric` | voyages \| units \| delay_days \| events | 고정 |
| `bucket` | day \| week \| month | 고정 |
| `*_uri` | 실제 인스턴스 URI | 별칭 검색(T06) 선행 |

**URI는 LLM이 생성하지 않는다.** 사용자가 "수에즈"라고 하면 T06으로 별칭을 조회해
URI를 얻은 뒤 본 템플릿에 넘긴다. LLM에게 URI를 만들라고 하면 지어낸다.

---

## 라우팅 절차

```
사용자 질문
   ↓
[1] 의도 분류: 28개 템플릿 중 선택 (LLM)
   ↓
[2] 파라미터 추출: 슬롯 채우기 (LLM)
   ↓
[3] URI 해석: 별칭 → URI (온톨로지, T06)
   ↓  실패 시 → 미매칭 로그 + 사용자에게 확인 요청
[4] 템플릿 실행 (SPARQL)
   ↓
[5] 결과 + 확신 수준 → 자연어 답변 (LLM)
```

3번이 있어서 LLM이 URI를 지어낼 여지가 없다. 이게 템플릿 방식의 핵심 이점이다.

### 템플릿에 없는 질문

전체의 5% 이하로 예상된다. 자유 SPARQL 생성으로 넘기되 가드레일을 건다.

1. 읽기 전용 — `INSERT`/`DELETE`/`DROP`/`LOAD`/`CLEAR` 포함 시 거부
2. 어휘 화이트리스트 — 온톨로지에 없는 클래스·속성 등장 시 거부
3. `LIMIT` 강제 삽입
4. 문법 선검증 후 1회 재생성 허용
5. 타임아웃

---

## 구현 우선순위

| 순위 | 템플릿 | 근거 |
|---|---|---|
| 1 | T06, T02, T03, T05 | 현황 조회. 매일 여는 이유 |
| 2 | T08, T09, T13 | 노출 진단. 계속 쓰는 이유 |
| 3 | T19, T21 | 집계와 델타. 기존 쿼리에 GROUP BY만 |
| 4 | T14~T17 | 제약 판정. 온톨로지 강점 시연 |
| 5 | T22, T24 | 예측 정확도. 신뢰 확보 + 평가 챕터 |
| 6 | T26, T27 | 보고서·메일 |
| 7 | T10, T11 | 조건부 조회 |
| 8 | T28, T18 | 품질·검증 |
| 9 | T01, T04, T07, T12, T20, T23, T25 | 나머지 |

1·2번 7개만 만들어도 **질문의 절반 이상을 커버**한다.

---

## 주의: 개별 구현 비권장 CQ

104개 중 아래 11개는 데이터 확보가 어렵거나 답이 자명해, 템플릿에 흡수되는 것 외에
별도 구현 가치가 낮다. 목록에는 남기되 우선순위 최하로 둔다.

L4, L5, L7, L8, M3, M4, M5, M7, N4, N5, N7, O6

특히 L5(선형·선령 구성)는 선대 전체 모집단이 공개 데이터에 없으므로,
답변 시 **"온톨로지에 등록된 선박 중"이라는 한정을 반드시 표기**해야 한다.
