# PCTC 교란 진단 온톨로지 사용 가이드 (v0.2)

완성차 해상운송(PCTC) 네트워크를 대상으로, 뉴스에서 감지된 해상 교란이
**우리 자산 중 무엇에 어떻게 영향을 주는지**를 판정하기 위한 온톨로지다.

---

## 0. 서비스 경계

이 온톨로지는 의도적으로 **탐지와 진단까지만** 다룬다.

| 단계 | 산출물 | 포함 |
|---|---|---|
| 탐지 Detective | 사건 발생·유형·위치 식별 | 포함 |
| 진단 Diagnostic | 영향 항차·기항·화물·수요지, 영향 물동량 | **핵심** |
| 선택지 제시 Descriptive | 제약을 만족하는 대체 항만 목록 | 제외 |
| 권고 Prescriptive | "○○로 우회하십시오" | 제외 |

권고를 뺀 이유는 세 가지다. 공개 데이터로는 용선 계약·슬롯 예약·하역사 계약 같은
권고의 전제조건을 알 수 없고, 권고의 정오는 반사실이라 평가가 불가능하며,
현업의 판단 영역과 충돌해 도입 저항을 만든다.

---

## 1. 빠른 시작

```bash
pip install rdflib

python build_ontology.py            # pctc-ontology.ttl 생성
python run_cq.py                    # CQ 쿼리 실행 및 검증
python run_cq.py --list             # 쿼리 목록
python run_cq.py --only B4-v0.2     # 특정 쿼리만
```

기대 출력의 마지막 줄:

```
B4 판정 비교: v0.1 2건 -> v0.2 1건 (과탐지 1건 제거)
```

Protégé에서 열어보려면 생성된 `pctc-ontology.ttl`을 그대로 열면 된다.
추론기(HermiT/Pellet)를 돌리려면 빌드 시 전개를 끄는 편이 낫다.

```bash
python build_ontology.py --no-materialize --out pctc-raw.ttl
```

---

## 2. 구조 개요

```
사건 계층    CrisisCluster → DisruptionEvent → NewsArticle
                     ↓ affects
지리 계층    Chokepoint (Canal/Strait) · Port · Country
                     ↑ atChokepoint
네트워크     Route → RouteLeg → ChokepointTransit
                     ↑ follows
운항 계층    Voyage → PortCall (sequenceOrder)
                     ↑ dischargedAt
수요 계층    Cargo → Market / Plant
```

전체 진단은 위에서 아래로 내려가는 한 번의 그래프 순회다.

> 사건이 요충지를 지목 → 그 요충지를 지나는 구간 → 그 구간을 포함한 항로 →
> 그 항로를 따르는 항차 → 통과 예상 시각이 사건 기간과 겹치는가 →
> 겹친다면 그 항차의 이후 기항들 → 각 기항에서 내릴 화물 → 화물의 최종 수요지

---

## 3. 핵심 설계 판단

### 3.1 Route(계획)와 Voyage(실행)의 분리

`Route`는 반복되는 서비스 노선, `Voyage`는 그 노선의 1회 실행이다.
합치면 "항로가 8월 12일에 지연됐다"처럼 성립하지 않는 문장이 나온다.

`Vessel`과 `Route`를 직접 잇지 않은 것도 같은 이유다. 배선은 시간에 따라 변하므로
`Voyage`를 경유하게 해서 시간 모델링 문제를 우회했다.

### 3.2 PortCall의 구체화

`Voyage`–`Port` 사이에 순번·ETA·상태 3개가 붙는 n항 관계라 클래스로 승격했다.
후속 기항의 연쇄 지연(B5)이 전적으로 `sequenceOrder`에 의존한다.

### 3.3 Cargo를 Voyage가 아니라 PortCall에 연결

`Cargo –dischargedAt→ PortCall` 구조라서 "3번 기항이 밀리면 어느 화물이 밀리는가"가
바로 나온다. `Voyage`에 직접 붙였다면 항차 단위로 뭉뚱그려져 해상도가 떨어진다.

### 3.4 RouteLeg와 ChokepointTransit

요충지 통과 예상 시각을 얻으려면 항로를 구간으로 쪼개야 한다.
한 구간이 여러 요충지를 지나므로(싱가포르→브레머하펜은 말라카와 수에즈를 모두 통과)
오프셋을 구간에 직접 붙일 수 없어 `(구간, 요충지)` 쌍을 한 번 더 구체화했다.

```
통과 예상 시각 = 직전 기항의 plannedEtd + transitOffsetHours
판정 구간      = 통과 예상 시각 ± transitWindowHours
```

**정렬 규약**: `legOrder = n`인 구간은 `sequenceOrder = n`인 기항에서 출발한다.
이 규약이 깨지면 통과 시각 계산이 조용히 틀린다. 빌더의 검증 쿼리가 이를 잡는다.

### 3.5 속성 체인으로 하위 구조를 숨김

```
hasLeg ∘ hasTransit ∘ atChokepoint  ⊑  transitsChokepoint
```

`RouteLeg` 도입으로 v0.1의 B1 쿼리가 깨질 뻔했지만, 속성 체인 공리로
`Route transitsChokepoint Chokepoint`를 추론시켜 **기존 쿼리를 한 줄도 고치지 않았다.**
스키마를 정밀화하면서 인터페이스를 유지하는 방식으로 앞으로도 쓸 만하다.

### 3.6 certaintyLevel은 스키마 필수

공개 데이터 기반이라 `Voyage`와 `Cargo`는 대부분 추정치다.
보고서에서 확정/추정이 구분되지 않으면 신뢰를 잃으므로,
`confirmed | estimated | inferred`를 처음부터 스키마에 넣었다.

### 3.7 사건 분류의 이중 축

| 축 | 표현 방식 | 값 |
|---|---|---|
| `observedType` | `DisruptionEvent`의 하위클래스 | 파업 / 기상 / 무력충돌 / 사고 / 적체 / 규제 |
| `propagationType` | 개체를 가리키는 속성 | 경로위기 / 공급원위기 / 해운운송체계위기 |

전자는 뉴스에서 관측되는 것, 후자는 그래프 경로를 결정하는 것이다.
분리 덕에 이런 검증 규칙이 가능해진다.

> 경로위기로 분류됐는데 `affects` 대상에 `Chokepoint`가 없으면 → 분류 오류로 기각

전파 유형 3분류는 KMI 연구(전형모·김한나, 2026)의 분류를 차용했다.
다만 완성차 PCTC 서비스에서는 **경로위기가 주 대상**이고 운송체계위기가 부차,
공급원위기는 사실상 범위 밖이다.

---

## 4. 실무에서 걸린 함정 세 가지

빌드와 쿼리를 실제로 돌리면서 발견한 것들이다. 다른 환경에서도 똑같이 재발한다.

### 4.1 하위클래스 타입이 자동으로 전개되지 않는다

`SUEZ`는 `Canal`로 선언되고 `Canal ⊑ Chokepoint`지만, rdflib에는 RDFS 추론이 없어
`?x a pctc:Chokepoint`가 매칭되지 않는다.

쿼리마다 `a/rdfs:subClassOf*`를 쓰면 해결되지만, **이후 단계에서 LLM이 SPARQL을
생성할 때 매번 속성 경로를 정확히 쓰리라 기대하기 어렵다.**
빌더의 `materialize_subclass_types()`가 데이터 쪽에서 미리 전개한다.

### 4.2 평문 리터럴과 xsd:string이 매칭되지 않는다

RDF 1.1에서는 같은 값이지만 rdflib의 BGP 매칭은 구분한다.

```sparql
?c pctc:lifecycleState "active"          # 매칭 실패
?c pctc:lifecycleState "active"^^xsd:string   # 매칭 성공
```

LLM은 거의 항상 전자로 쓴다. 그래서 빌더가 문자열을 datatype 없이 생성한다.

### 4.3 SPARQL의 형변환은 엔진마다 다르다

`xsd:integer(?x)`에 소수 리터럴을 넣으면 rdflib에서 실패한다.
그래서 통과 오프셋을 **일 단위 소수가 아니라 정수 시간**으로 저장한다
(14일 = 336시간). 형변환 없이 `PT336H`를 만들 수 있어 엔진 호환성이 좋다.

---

## 5. 확장하는 법

### 5.1 클래스 추가

`build_ontology.py`의 `CLASSES` 리스트에 한 줄 추가한다.

```python
ClassDef("Terminal", "터미널", "Port", "항만 내 개별 터미널",
         exact_one=["belongsToPort"])
```

`exact_one`에 넣은 속성은 `owl:cardinality 1` 제약으로 변환된다.

### 5.2 속성 추가

```python
ObjectPropDef("belongsToPort", "소속 항만", "Terminal", "Port", functional=True)
DataPropDef("berthCount", "선석 수", "Terminal", XSD.integer)
```

객체속성 이름은 인스턴스 적재 시 값이 URI 참조인지 리터럴인지 판별하는 데도
쓰이므로, 반드시 `OBJECT_PROPS`에 등록해야 한다.

### 5.3 인스턴스 추가

```python
("TERM_BRV_CT4", "Terminal", {
    "belongsToPort": "PORT_DEBRV",
    "berthCount": 4}),
```

리스트 값은 자동으로 여러 트리플이 된다.

### 5.4 검증 규칙 추가

`VALIDATION_QUERIES`에 SELECT 쿼리를 넣으면 **결과가 나오는 것이 곧 위반**이다.
빌드할 때마다 자동 실행된다.

---

## 6. 클래스 참조

| 계층 | 클래스 | 주요 속성 |
|---|---|---|
| 지리 | `Port` | `hasLocode`, `placeName`, `hasAlias`, `maxDraft` |
| | `Chokepoint` (`Canal`, `Strait`) | `placeName`, `hasAlias` |
| 네트워크 | `Route` | `hasLeg`, `belongsToLane`, `transitsChokepoint`(추론) |
| | `RouteLeg` | `legOrder`, `fromPort`, `toPort`, `legDistanceNm` |
| | `ChokepointTransit` | `atChokepoint`, `transitOffsetHours`, `transitWindowHours` |
| 운항 | `Vessel` / `PCTC` | `imoNumber`(역함수), `ceuCapacity`, `designDraft` |
| | `Voyage` | `voyageId`, `follows`, `performedBy`, `certaintyLevel` |
| | `PortCall` | `sequenceOrder`, `callsAt`, `plannedEta`, `plannedEtd` |
| 수요 | `Cargo` | `dischargedAt`, `estimatedUnits`, `destinedFor` |
| | `Market` / `Plant` | `placeName` |
| 사건 | `CrisisCluster` | `clusterId`, `lifecycleState`, `hasPropagationType` |
| | `DisruptionEvent` (6개 하위) | `affects`, `eventStart`, `eventEnd`, `belongsToCluster` |
| 증거 | `NewsArticle` | `headline`, `publishedAt`, `reportsEvent` |
| | `Source` | `sourceName`, `sourceTier` |

`imoNumber`가 역함수 속성인 점은 실용적으로 중요하다. 여러 공개 소스에서 같은 선박을
다른 이름으로 수집해도 IMO 번호가 같으면 추론기가 동일 개체로 병합한다.

---

## 7. 알려진 한계

| 한계 | 영향 | 대응 |
|---|---|---|
| 항차·화물이 실데이터가 아님 | 물동량은 추정치 | `certaintyLevel`로 표기, AIS·무역통계 연계로 개선 |
| 통과 시각이 표준 소요일 기반 | 실제 선속·기상 미반영 | `transitWindowHours`로 오차 흡수 |
| 고객사 마스터 없음 | 수신자별 개인화 불가 | 수요지 단위로 대체하거나 가상 고객사 프로필 정의 |
| 2차 전파(C군) 미구현 | 선복 재배치·운임 영향 못 봄 | `mayCause` 유형 규칙으로 v0.3에서 추가 |
| 대체 항만 판정 없음 | 의도적 제외 | 서비스 경계 유지 |

---

## 8. 파일 구성

```
build_ontology.py    스키마·인스턴스 선언 및 TTL 생성
run_cq.py            CQ 쿼리 실행 및 v0.1/v0.2 비교
pctc-ontology.ttl    생성 결과물
ONTOLOGY_GUIDE.md    이 문서
ROADMAP.md           뉴스 API부터 보고서 생성까지의 구축 로드맵
```
