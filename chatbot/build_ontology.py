"""
PCTC 해상운송 교란 진단 온톨로지 빌더 (v0.2)

선언적 테이블에서 OWL 스키마와 샘플 인스턴스를 생성해 Turtle로 내보낸다.
TTL 을 직접 손으로 쓰지 않는 이유:
  - 스키마 변경이 반복될 때 오타/누락이 급격히 늘어난다
  - 클래스/속성 목록이 파이썬 자료구조로 있으면 문서 생성, 검증,
    LLM 프롬프트용 스키마 요약을 같은 원천에서 뽑을 수 있다

사용:
    python build_ontology.py                 # pctc-ontology.ttl 생성
    python build_ontology.py --out my.ttl    # 경로 지정
    python build_ontology.py --schema-only   # 인스턴스 제외
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field

from rdflib import Graph, Namespace, Literal, BNode, RDF, RDFS, OWL, XSD, URIRef
from rdflib.collection import Collection

import paths

# --------------------------------------------------------------------------
# 네임스페이스
# --------------------------------------------------------------------------

PCTC = Namespace("http://example.org/pctc#")
DCT = Namespace("http://purl.org/dc/terms/")
ONTOLOGY_IRI = URIRef("http://example.org/pctc")
VERSION = "0.2"


# --------------------------------------------------------------------------
# 선언 자료구조
# --------------------------------------------------------------------------

@dataclass
class ClassDef:
    name: str
    label: str
    parent: str | None = None
    comment: str | None = None
    # (속성명, 카디널리티) - owl:cardinality 제약으로 변환된다
    exact_one: list[str] = field(default_factory=list)


@dataclass
class ObjectPropDef:
    name: str
    label: str
    domain: str | None = None
    range: str | None = None
    functional: bool = False
    inverse_of: str | None = None
    chain: list[str] | None = None      # owl:propertyChainAxiom
    comment: str | None = None


@dataclass
class DataPropDef:
    name: str
    label: str
    domain: str | None = None
    range: URIRef = XSD.string
    functional: bool = False
    inverse_functional: bool = False
    comment: str | None = None


# --------------------------------------------------------------------------
# 스키마 선언
# --------------------------------------------------------------------------

CLASSES: list[ClassDef] = [
    # 최상위 구분
    ClassDef("GeoEntity", "지리 개체"),
    ClassDef("NetworkEntity", "네트워크 개체"),
    ClassDef("OperationEntity", "운항 개체"),
    ClassDef("DemandEntity", "수요 개체"),
    ClassDef("EvidenceEntity", "증거 개체"),

    # 지리
    ClassDef("Port", "항만", "GeoEntity"),
    ClassDef("Chokepoint", "요충지", "GeoEntity",
             "우회 대안이 제한적인 해상 병목 지점"),
    ClassDef("Canal", "운하", "Chokepoint"),
    ClassDef("Strait", "해협", "Chokepoint"),
    ClassDef("SeaArea", "해역", "GeoEntity"),
    ClassDef("Country", "국가", "GeoEntity"),

    # 네트워크
    ClassDef("Route", "항로", "NetworkEntity",
             "반복 운항되는 서비스 노선. 순서 있는 RouteLeg 로 구성된다"),
    ClassDef("RouteLeg", "항로 구간", "NetworkEntity",
             "항만 간 1개 구간. [정렬 규약] legOrder=n 인 구간은 sequenceOrder=n 인 기항에서 출발한다",
             exact_one=["fromPort", "toPort", "legOrder"]),
    ClassDef("ChokepointTransit", "요충지 통과", "NetworkEntity",
             "(구간, 요충지) 쌍의 구체화. 한 구간이 복수 요충지를 지나므로 분리했다",
             exact_one=["atChokepoint"]),
    ClassDef("TradeLane", "트레이드레인", "NetworkEntity"),

    # 운항
    ClassDef("Vessel", "선박", "OperationEntity"),
    ClassDef("PCTC", "자동차운반선", "Vessel"),
    ClassDef("Voyage", "항차", "OperationEntity",
             "특정 선박이 특정 항로를 1회 운항하는 실행 단위",
             exact_one=["performedBy", "follows"]),
    ClassDef("PortCall", "기항", "OperationEntity",
             "Voyage-Port 사이 n항 관계의 구체화",
             exact_one=["partOfVoyage", "callsAt", "sequenceOrder"]),

    # 수요
    ClassDef("Cargo", "화물", "DemandEntity"),
    ClassDef("DemandPoint", "수요지", "DemandEntity"),
    ClassDef("Market", "판매시장", "DemandPoint"),
    ClassDef("Plant", "생산공장", "DemandPoint"),

    # 사건 - observedType 은 하위클래스로 표현
    ClassDef("CrisisCluster", "위기 클러스터", None,
             "하나의 위기 사건을 식별하는 메타데이터 묶음. 유사 키워드 사건 간 혼동을 줄인다"),
    ClassDef("DisruptionEvent", "교란 사건", None,
             "관측된 개별 교란 사건. 하위 클래스가 observedType 을 나타낸다"),
    ClassDef("PortStrike", "항만 파업", "DisruptionEvent"),
    ClassDef("WeatherDisruption", "기상 교란", "DisruptionEvent"),
    ClassDef("ArmedConflict", "무력 충돌", "DisruptionEvent"),
    ClassDef("MaritimeAccident", "해상 사고", "DisruptionEvent"),
    ClassDef("PortCongestion", "항만 적체", "DisruptionEvent"),
    ClassDef("RegulatoryRestriction", "규제 제한", "DisruptionEvent"),
    ClassDef("PropagationType", "전파 유형", None,
             "전파 메커니즘 분류. observedType 과 직교하는 축이다"),

    # 증거
    ClassDef("NewsArticle", "뉴스 기사", "EvidenceEntity"),
    ClassDef("Source", "출처", "EvidenceEntity"),
    ClassDef("ContractClause", "운송약관 조항", "EvidenceEntity",
             "선하증권(B/L) 약관의 개별 조항. 증거 개체로 두는 이유: 이 조항은 "
             "'사건이 나면 무슨 문제가 생기는가'에 대해 우리가 인용할 수 있는 "
             "1차 근거이지, 우리가 만들어낸 판단이 아니다. 법적 책임 판정은 "
             "이 시스템의 범위 밖이며, 여기서는 '어느 조항의 열거 사유에 "
             "해당하는가'까지만 다룬다"),
]

DISJOINT_GROUPS: list[list[str]] = [
    ["Port", "Chokepoint", "SeaArea", "Country"],
]

OBJECT_PROPS: list[ObjectPropDef] = [
    # 네트워크
    ObjectPropDef("hasLeg", "구간 보유", "Route", "RouteLeg"),
    ObjectPropDef("hasTransit", "요충지 통과 보유", "RouteLeg", "ChokepointTransit"),
    ObjectPropDef("atChokepoint", "통과 요충지", "ChokepointTransit", "Chokepoint",
                  functional=True),
    ObjectPropDef("fromPort", "출발 항만", "RouteLeg", "Port", functional=True),
    ObjectPropDef("toPort", "도착 항만", "RouteLeg", "Port", functional=True),
    ObjectPropDef(
        "transitsChokepoint", "요충지 경유", "Route", "Chokepoint",
        chain=["hasLeg", "hasTransit", "atChokepoint"],
        comment="속성 체인으로 추론된다. v0.1 의 B1~B3 쿼리를 수정 없이 재사용하기 위한 장치",
    ),
    ObjectPropDef("belongsToLane", "소속 트레이드레인", "Route", "TradeLane"),

    # 운항
    ObjectPropDef("hasPortCall", "기항 보유", "Voyage", "PortCall",
                  inverse_of="partOfVoyage"),
    ObjectPropDef("partOfVoyage", "소속 항차", "PortCall", "Voyage", functional=True),
    ObjectPropDef("callsAt", "기항 항만", "PortCall", "Port", functional=True),
    ObjectPropDef("follows", "운항 항로", "Voyage", "Route", functional=True),
    ObjectPropDef("performedBy", "수행 선박", "Voyage", "Vessel", functional=True),

    # 수요
    ObjectPropDef("loadedAt", "적재 기항", "Cargo", "PortCall", functional=True),
    ObjectPropDef("dischargedAt", "양하 기항", "Cargo", "PortCall", functional=True,
                  comment="화물을 Voyage 가 아닌 PortCall 에 연결해 기항 단위 해상도를 확보한다"),
    ObjectPropDef("destinedFor", "최종 수요지", "Cargo", "DemandPoint", functional=True),
    ObjectPropDef("locatedIn", "소재 국가", "GeoEntity", "Country"),
    ObjectPropDef(
        "containsChokepoint", "포함 요충지", "SeaArea", "Chokepoint",
        comment="해역이 어느 요충지를 품는가. 보도는 '홍해에서 공격'처럼 "
                "해역 단위로 쓰지만 노출 판정은 요충지 통과로 이뤄진다. "
                "이 연결이 없으면 홍해 사건은 그래프에 들어와도 어떤 항차와도 "
                "이어지지 않아, 커버리지가 늘어난 것처럼 보이면서 실제 판정은 "
                "0건인 상태가 된다",
    ),

    # 사건 / 증거
    ObjectPropDef("affects", "영향 대상", "DisruptionEvent", "GeoEntity"),
    ObjectPropDef("belongsToCluster", "소속 클러스터", "DisruptionEvent", "CrisisCluster",
                  functional=True),
    ObjectPropDef("hasPropagationType", "전파 유형", None, "PropagationType",
                  comment="CrisisCluster 에 주로 부여한다"),
    ObjectPropDef("relatedChokepoint", "관련 요충지", "CrisisCluster", "Chokepoint"),
    ObjectPropDef("reportsEvent", "보도 사건", "NewsArticle", "DisruptionEvent"),
    ObjectPropDef(
        "coversEventClass", "적용 사건 유형", "ContractClause", None,
        comment="조항이 어느 사건 '유형'을 열거하는가. range 를 두지 않는 이유: "
                "값이 개체가 아니라 클래스다(OWL 2 punning). rdflib 은 추론기 "
                "없이도 `?event a ?type . ?clause coversEventClass ?type` 을 "
                "그대로 매칭하므로, 유형 매핑을 문자열 비교로 흉내낼 필요가 없다",
    ),
    ObjectPropDef("publishedBy", "게재 출처", "NewsArticle", "Source", functional=True),
]

# --------------------------------------------------------------------------
# 통제 어휘 (controlled vocabulary)
#
# 문자열 속성의 허용값 집합. OWL `owl:oneOf` 로 선언하지 않고 파이썬 목록으로
# 두는 이유: rdflib 에는 추론기가 없어(위 rdflib 함정 참조) 공리를 적어봐야
# 위반이 잡히지 않는다. 적어두고 지켜지지 않는 제약은 없는 제약보다 나쁘다.
#
# 대신 이 목록이 두 곳에서 실제로 강제된다.
#   1. LLM 함수 스키마의 enum (`llm/extraction.py` 가 런타임에 읽어간다)
#   2. Pydantic 검증기 (`llm/models.py`)
# 값을 늘리면 프롬프트와 검증이 자동으로 같이 는다. 이게 enum 하드코딩
# 금지 원칙이 실제로 성립하는 지점이다.
# --------------------------------------------------------------------------

CERTAINTY_LEVELS = ["confirmed", "estimated", "inferred"]
LIFECYCLE_STATES = ["emerging", "active", "de-escalating", "resolved"]

# 약관 조항이 화주·운송인 사이에 만드는 효과의 종류. 조항 원문에서 읽어낸
# 것만 넣는다 — 여기에 '위험도' 같은 우리가 만든 축을 섞으면, 인용 가능한
# 사실과 우리 해석이 같은 컬럼에 앉게 된다.
CLAUSE_EFFECTS = [
    "면책",        # 운송인이 책임지지 않는다
    "재량조치",    # 운송인이 양하·회항·대체경로를 선택할 수 있다
    "비용전가",    # 그 조치의 위험과 비용을 화주가 부담한다
    "유치권",      # 운송인이 화물에 대해 유치권을 갖는다
    "추가정산",    # 할증보험료·추가운임 등 별도 청구가 발생한다
    "공동해손",    # 화주가 공동해손 분담에 참여한다
    "청구기한",    # 제척기간 — 놓치면 청구권 자체가 소멸한다
]

# eventStatus 는 LLM 이 고르지 않는다. 사건 종료 추정 시각과 현재 시각을
# 비교해 결정론적으로 정한다(extractor/promote.py). 그래서 enum 으로
# 주입되지 않으며, 여기 있는 건 값의 출처를 한곳에 모으기 위해서다.
EVENT_STATUSES = ["ongoing", "resolved"]
VERIFICATION_STATES = ["candidate", "verified", "rejected"]


def observed_types() -> list[str]:
    """
    observedType 허용값 = DisruptionEvent 의 하위클래스 이름들.

    별도 목록을 두지 않는 이유: 사건 유형은 이미 클래스 계층으로 표현돼
    있고(PortStrike ⊑ DisruptionEvent), 목록을 따로 관리하면 클래스를
    추가했는데 추출 스키마는 모르는 상태가 조용히 생긴다.
    """
    return [c.name for c in CLASSES if c.parent == "DisruptionEvent"]


def propagation_types() -> list[str]:
    """전파유형 허용값. PROPAGATION_TYPES 인스턴스 선언에서 뽑는다."""
    return [name for name, _, _ in PROPAGATION_TYPES]


DATA_PROPS: list[DataPropDef] = [
    DataPropDef("hasLocode", "UN/LOCODE", "Port", XSD.string, functional=True),
    DataPropDef("placeName", "지명", "GeoEntity", XSD.string),
    DataPropDef("hasAlias", "표기 변형", None, XSD.string,
                comment="뉴스 표기 변형 매칭용. 검색어 도출의 원천이기도 하다. "
                        "domain 을 두지 않는 이유: 표기 변형은 지리 개체만의 "
                        "속성이 아니다. 사건도 '부산항 파업'처럼 축약형으로 "
                        "불리며, domain 을 GeoEntity 로 두면 그런 사건이 "
                        "GeoEntity 로 추론되어 버린다(OWL 의 domain 은 제약이 "
                        "아니라 추론 공리다)"),
    DataPropDef("maxDraft", "최대 허용 흘수", "Port", XSD.decimal),

    DataPropDef("imoNumber", "IMO 번호", "Vessel", XSD.string,
                functional=True, inverse_functional=True,
                comment="역함수 속성. 서로 다른 소스의 동일 선박을 추론기가 병합한다"),
    DataPropDef("vesselName", "선명", "Vessel", XSD.string),
    DataPropDef("ceuCapacity", "적재 능력(CEU)", "Vessel", XSD.integer),
    DataPropDef("designDraft", "설계 흘수", "Vessel", XSD.decimal),

    DataPropDef("legOrder", "구간 순번", "RouteLeg", XSD.integer, functional=True),
    DataPropDef("legDistanceNm", "구간 거리(해리)", "RouteLeg", XSD.decimal),
    DataPropDef("plannedDurationDays", "구간 표준 소요일", "RouteLeg", XSD.decimal),
    DataPropDef("transitOffsetHours", "통과 오프셋(시)", "ChokepointTransit", XSD.integer,
                comment="구간 출발(직전 기항 ETD)로부터 요충지 통과까지의 시간. "
                        "일 단위 소수 대신 정수 시를 쓰는 이유는 SPARQL 에서 "
                        "xsd:duration 생성 시 형변환이 필요 없기 때문이다. 14일=336"),
    DataPropDef("transitWindowHours", "통과 허용오차(시)", "ChokepointTransit", XSD.integer,
                comment="공개 데이터 기반 추정이므로 통과 시각에 +- 오차를 둔다. 기본 36(1.5일)"),
    DataPropDef("transitShare", "통과 물량 비중", "ChokepointTransit", XSD.decimal),

    DataPropDef("voyageId", "항차 번호", "Voyage", XSD.string),
    DataPropDef("departureDate", "출항일", "Voyage", XSD.dateTime),
    DataPropDef("plannedArrivalDate", "최종 도착 예정일", "Voyage", XSD.dateTime),

    DataPropDef("sequenceOrder", "기항 순번", "PortCall", XSD.integer, functional=True),
    DataPropDef("plannedEta", "입항 예정", "PortCall", XSD.dateTime),
    DataPropDef("plannedEtd", "출항 예정", "PortCall", XSD.dateTime),

    DataPropDef("cargoType", "화물 유형", "Cargo", XSD.string),
    DataPropDef("estimatedUnits", "추정 대수", "Cargo", XSD.integer),
    DataPropDef("certaintyLevel", "확신 수준", None, XSD.string,
                comment=" | ".join(CERTAINTY_LEVELS)),

    DataPropDef("eventStart", "사건 시작", "DisruptionEvent", XSD.dateTime),
    DataPropDef("eventEnd", "사건 종료", "DisruptionEvent", XSD.dateTime),
    DataPropDef("eventStatus", "사건 상태", "DisruptionEvent", XSD.string,
                comment=" | ".join(EVENT_STATUSES)),
    DataPropDef("verificationState", "검증 상태", "DisruptionEvent", XSD.string,
                comment=" | ".join(VERIFICATION_STATES)),

    DataPropDef("clusterId", "클러스터 ID", "CrisisCluster", XSD.string, functional=True),
    DataPropDef("clusterKeyword", "클러스터 키워드", "CrisisCluster", XSD.string),
    DataPropDef("lifecycleState", "수명주기 상태", "CrisisCluster", XSD.string,
                comment=" | ".join(LIFECYCLE_STATES)),
    DataPropDef("clusterStart", "클러스터 시작", "CrisisCluster", XSD.dateTime),

    DataPropDef("publishedAt", "게재 시각", "NewsArticle", XSD.dateTime),
    DataPropDef("headline", "표제", "NewsArticle", XSD.string),
    DataPropDef("articleUrl", "기사 원문 URL", "NewsArticle", XSD.anyURI),
    DataPropDef("evidenceQuote", "사건 근거 발췌", "NewsArticle", XSD.string,
                comment="기사에서 사건 구조화에 직접 사용한 짧은 원문 발췌"),
    DataPropDef("clauseRef", "조항 번호", "ContractClause", XSD.string,
                functional=True),
    DataPropDef("clauseTitle", "조항 제목", "ContractClause", XSD.string),
    DataPropDef("clauseEffect", "계약상 효과", "ContractClause", XSD.string,
                comment=" | ".join(CLAUSE_EFFECTS)),
    DataPropDef("clauseText", "조항 발췌", "ContractClause", XSD.string,
                comment="원문 발췌. 요약하지 않는다 — 요약하는 순간 인용이 "
                        "아니라 해석이 되고, 그 해석의 책임은 우리에게 온다"),

    DataPropDef("sourceName", "출처명", "Source", XSD.string),
    DataPropDef("sourceTier", "출처 신뢰 등급", "Source", XSD.integer,
                comment="1=1차 출처(운하청/항만청/IMO), 2=주요 통신사, 3=일반 매체"),
]

# PropagationType 개체
PROPAGATION_TYPES = [
    ("RouteCrisis", "경로위기",
     "해협/운하 통항 제한으로 해당 경로 경유 흐름이 제약되는 위기. Chokepoint 를 반드시 경유해야 한다"),
    ("SourceCrisis", "공급원위기",
     "수출국 규제/분쟁 등으로 공급 가능량이 감소하는 위기. 완성차 PCTC 서비스에서는 범위 밖에 가깝다"),
    ("ShippingSystemCrisis", "해운운송체계위기",
     "선복/항만 처리능력/운임 등 운송체계 제약이 다수 흐름에 영향을 주는 위기"),
]


# --------------------------------------------------------------------------
# 샘플 인스턴스 선언
#   시나리오: 2026-08-05 ~ 08-12 수에즈 통항 제한
#   항차 2개 중 1개만 실제 노출 (v0.1 방식은 2개 모두 오탐)
# --------------------------------------------------------------------------

INSTANCES: list[tuple[str, str, dict]] = [
    # (개체명, 클래스, 속성 dict)
    # 표기 변형의 원천은 실제 수집 데이터다. 여기 있는 러시아어·세르비아어
    # 표기는 상상해서 넣은 게 아니라 GDELT 수집분에서 E1 미매칭으로 떨어진
    # 것들이다(eval/unmatched_alias.jsonl). 미매칭 로그 -> 온톨로지 확장의
    # 두 번째 사례이며, 첫 사례는 '부산항 파업'이었다.
    ("SUEZ", "Canal", {
        "placeName": "수에즈 운하",
        "hasAlias": ["Suez Canal", "수에즈운하", "수에즈",
                     "Суэцкий канал"]}),
    ("BABELMANDEB", "Strait", {
        "placeName": "바브엘만데브 해협",
        "hasAlias": ["Bab el-Mandeb", "바브엘만데브",
                     "Баб-эль-Мандебский пролив", "Баб-эль-Мандеб"]}),
    ("MALACCA", "Strait", {
        "placeName": "말라카 해협",
        "hasAlias": ["Strait of Malacca", "말라카해협"]}),
    ("HORMUZ", "Strait", {
        "placeName": "호르무즈 해협",
        "hasAlias": ["Strait of Hormuz", "Hormuz", "호르무즈",
                     "Ормуз", "Ормуза", "Ормуски мореуз"]}),

    # 해역. 요충지가 아니므로 그 자체로는 통과 판정의 대상이 아니지만,
    # 보도는 이 단위로 쓰인다("홍해에서 상선 피격"). containsChokepoint 로
    # 요충지에 이어야 노출 판정까지 연결된다.
    ("RED_SEA", "SeaArea", {
        "placeName": "홍해",
        "hasAlias": ["Red Sea", "홍해", "Красное море", "Црвено море"],
        "containsChokepoint": ["SUEZ", "BABELMANDEB"]}),

    ("KR", "Country", {"placeName": "대한민국"}),
    ("SG", "Country", {"placeName": "싱가포르"}),
    ("DE", "Country", {"placeName": "독일"}),
    ("BE", "Country", {"placeName": "벨기에"}),

    # 항만 표기 변형: 뉴스는 '울산항'과 'Ulsan'을 섞어 쓴다. 이 값들이 곧
    # 수집 검색어가 되므로(ROADMAP 1.1) 표기가 빈약하면 수집 범위도 좁아진다.
    ("PORT_KRUSN", "Port", {"hasLocode": "KRUSN", "placeName": "울산항",
                            "hasAlias": ["Ulsan", "Port of Ulsan", "울산"],
                            "maxDraft": 14.0, "locatedIn": "KR"}),
    ("PORT_KRPUS", "Port", {"hasLocode": "KRPUS", "placeName": "부산항",
                            "hasAlias": ["Busan", "Port of Busan", "부산신항"],
                            "maxDraft": 17.0, "locatedIn": "KR"}),
    ("PORT_SGSIN", "Port", {"hasLocode": "SGSIN", "placeName": "싱가포르항",
                            "hasAlias": ["Singapore", "Port of Singapore",
                                         "싱가포르"],
                            "maxDraft": 16.0, "locatedIn": "SG"}),
    ("PORT_DEBRV", "Port", {"hasLocode": "DEBRV", "placeName": "브레머하펜항",
                            "hasAlias": ["Bremerhaven", "브레머하펜"],
                            "maxDraft": 14.5, "locatedIn": "DE"}),
    ("PORT_BEZEE", "Port", {"hasLocode": "BEZEE", "placeName": "제브뤼헤항",
                            "hasAlias": ["Zeebrugge", "제브뤼헤"],
                            "maxDraft": 15.0, "locatedIn": "BE"}),

    ("LANE_FE_EU", "TradeLane", {"placeName": "극동-북유럽"}),

    ("ROUTE_FEA1", "Route", {
        "label": "극동-유럽 완성차 노선 FEA1",
        "belongsToLane": "LANE_FE_EU",
        "hasLeg": ["LEG_FEA1_1", "LEG_FEA1_2", "LEG_FEA1_3"]}),

    ("LEG_FEA1_1", "RouteLeg", {
        "legOrder": 1, "fromPort": "PORT_KRUSN", "toPort": "PORT_SGSIN",
        "legDistanceNm": 2650, "plannedDurationDays": 9}),
    ("LEG_FEA1_2", "RouteLeg", {
        "legOrder": 2, "fromPort": "PORT_SGSIN", "toPort": "PORT_DEBRV",
        "legDistanceNm": 8300, "plannedDurationDays": 23,
        "hasTransit": ["TR_FEA1_MALACCA", "TR_FEA1_SUEZ"]}),
    ("LEG_FEA1_3", "RouteLeg", {
        "legOrder": 3, "fromPort": "PORT_DEBRV", "toPort": "PORT_BEZEE",
        "legDistanceNm": 340, "plannedDurationDays": 2}),

    ("TR_FEA1_MALACCA", "ChokepointTransit", {
        "atChokepoint": "MALACCA", "transitOffsetHours": 24,
        "transitWindowHours": 24, "transitShare": 1.0}),
    ("TR_FEA1_SUEZ", "ChokepointTransit", {
        "atChokepoint": "SUEZ", "transitOffsetHours": 336,
        "transitWindowHours": 36, "transitShare": 1.0}),

    ("VSL_GLV001", "PCTC", {"imoNumber": "9876543", "vesselName": "SUNRISE ASCENT",
                            "ceuCapacity": 7000, "designDraft": 11.5}),
    ("VSL_GLV002", "PCTC", {"imoNumber": "9876544", "vesselName": "MERIDIAN DAWN",
                            "ceuCapacity": 6500, "designDraft": 11.2}),

    # 항차 A - 수에즈 통과 예상 08-08 -> 노출
    ("VOY_2026_0138", "Voyage", {
        "voyageId": "0138E", "follows": "ROUTE_FEA1", "performedBy": "VSL_GLV002",
        "departureDate": "2026-07-10T10:00:00",
        "plannedArrivalDate": "2026-08-18T16:00:00",
        "certaintyLevel": "estimated"}),
    ("PC_0138_1", "PortCall", {
        "partOfVoyage": "VOY_2026_0138", "callsAt": "PORT_KRUSN", "sequenceOrder": 1,
        "plannedEta": "2026-07-09T06:00:00", "plannedEtd": "2026-07-10T10:00:00"}),
    ("PC_0138_2", "PortCall", {
        "partOfVoyage": "VOY_2026_0138", "callsAt": "PORT_SGSIN", "sequenceOrder": 2,
        "plannedEta": "2026-07-21T12:00:00", "plannedEtd": "2026-07-25T08:00:00"}),
    ("PC_0138_3", "PortCall", {
        "partOfVoyage": "VOY_2026_0138", "callsAt": "PORT_DEBRV", "sequenceOrder": 3,
        "plannedEta": "2026-08-14T09:00:00", "plannedEtd": "2026-08-16T20:00:00"}),
    ("PC_0138_4", "PortCall", {
        "partOfVoyage": "VOY_2026_0138", "callsAt": "PORT_BEZEE", "sequenceOrder": 4,
        "plannedEta": "2026-08-18T16:00:00"}),
    ("CGO_0138_A", "Cargo", {
        "cargoType": "완성차 - 전기차", "estimatedUnits": 3500,
        "loadedAt": "PC_0138_1", "dischargedAt": "PC_0138_3",
        "destinedFor": "MKT_EU_NORTH", "certaintyLevel": "estimated"}),
    ("CGO_0138_B", "Cargo", {
        "cargoType": "완성차 - 하이브리드", "estimatedUnits": 1200,
        "loadedAt": "PC_0138_1", "dischargedAt": "PC_0138_4",
        "destinedFor": "MKT_EU_WEST", "certaintyLevel": "estimated"}),

    # 항차 B - 수에즈 통과 예상 08-15 -> 사건 종료 후, 비노출
    ("VOY_2026_0142", "Voyage", {
        "voyageId": "0142E", "follows": "ROUTE_FEA1", "performedBy": "VSL_GLV001",
        "departureDate": "2026-07-20T09:00:00",
        "plannedArrivalDate": "2026-08-28T18:00:00",
        "certaintyLevel": "estimated"}),
    ("PC_0142_1", "PortCall", {
        "partOfVoyage": "VOY_2026_0142", "callsAt": "PORT_KRUSN", "sequenceOrder": 1,
        "plannedEta": "2026-07-19T06:00:00", "plannedEtd": "2026-07-20T09:00:00"}),
    ("PC_0142_2", "PortCall", {
        "partOfVoyage": "VOY_2026_0142", "callsAt": "PORT_SGSIN", "sequenceOrder": 2,
        "plannedEta": "2026-07-31T14:00:00", "plannedEtd": "2026-08-01T20:00:00"}),
    ("PC_0142_3", "PortCall", {
        "partOfVoyage": "VOY_2026_0142", "callsAt": "PORT_DEBRV", "sequenceOrder": 3,
        "plannedEta": "2026-08-24T08:00:00", "plannedEtd": "2026-08-25T22:00:00"}),
    ("PC_0142_4", "PortCall", {
        "partOfVoyage": "VOY_2026_0142", "callsAt": "PORT_BEZEE", "sequenceOrder": 4,
        "plannedEta": "2026-08-28T18:00:00"}),
    ("CGO_0142_A", "Cargo", {
        "cargoType": "완성차 - 전기차", "estimatedUnits": 4200,
        "loadedAt": "PC_0142_1", "dischargedAt": "PC_0142_3",
        "destinedFor": "MKT_EU_NORTH", "certaintyLevel": "estimated"}),

    ("MKT_EU_NORTH", "Market", {"placeName": "북유럽 판매시장"}),
    ("MKT_EU_WEST", "Market", {"placeName": "서유럽 판매시장"}),

    # 위기 클러스터 / 사건 / 기사
    ("CLUSTER_REDSEA", "CrisisCluster", {
        "label": "홍해-수에즈 통항 불안정",
        "clusterId": "CL-REDSEA-001",
        "clusterKeyword": ["홍해", "수에즈", "바브엘만데브", "Red Sea", "Suez"],
        "hasPropagationType": "RouteCrisis",
        "relatedChokepoint": ["SUEZ", "BABELMANDEB"],
        "lifecycleState": "active",
        "clusterStart": "2023-11-19T00:00:00"}),
    ("EVT_SUEZ_20260805", "RegulatoryRestriction", {
        "label": "수에즈 통항 제한",
        # 사건도 축약형으로 불린다. label 하나만 두면 '수에즈 제한'처럼
        # 조금만 달리 부른 질문이 매칭에 실패한다.
        "hasAlias": ["수에즈 제한", "수에즈 통항 통제", "Suez transit restriction"],
        "belongsToCluster": "CLUSTER_REDSEA",
        "affects": "SUEZ",
        "eventStart": "2026-08-05T00:00:00",
        "eventEnd": "2026-08-12T00:00:00",
        "eventStatus": "ongoing"}),

    # ----------------------------------------------------------------
    # 운송약관 (Hyundai Glovis Bill of Lading Terms)
    #
    # '사건이 나면 우리 화물·항차에 무슨 문제가 생기는가'의 1차 근거다.
    # 특히 제7조(C)의 열거 사유가 우리 observedType 6종과 거의 그대로
    # 대응한다 — 사건 분류 체계를 우리가 지어낸 게 아니라는 확인이기도 하다.
    #
    # coversEventClass 는 클래스를 값으로 갖는다(punning). 하위클래스 전개가
    # 끝난 그래프에서는 사건이 자기 유형과 DisruptionEvent 로 모두 타이핑되므로,
    # DisruptionEvent 를 가리키는 조항은 모든 사건에 걸린다.
    # ----------------------------------------------------------------
    ("CLAUSE_5D", "ContractClause", {
        "clauseRef": "5(D)", "clauseTitle": "지연에 대한 면책",
        "clauseEffect": "면책",
        "coversEventClass": "DisruptionEvent",
        "clauseText": "The Carrier does not undertake that the Goods will arrive "
                      "at the port of discharge or place of delivery at any "
                      "particular time or in time to meet any particular market "
                      "or use, and the Carrier shall not be liable for any direct "
                      "or indirect loss or damage that is caused through delay."}),
    ("CLAUSE_5E", "ContractClause", {
        "clauseRef": "5(E)", "clauseTitle": "쟁의행위에 대한 면책",
        "clauseEffect": "면책",
        "coversEventClass": "PortStrike",
        "clauseText": "Neither the carrier nor the ship shall be responsible for "
                      "any loss, damage or delay, directly or indirectly caused "
                      "by or arising from strikes, lock-outs, labors disturbances, "
                      "trade disputes."}),
    ("CLAUSE_7A", "ContractClause", {
        "clauseRef": "7(A)", "clauseTitle": "위험 상황에서의 운송인 재량",
        "clauseEffect": "재량조치",
        "coversEventClass": "DisruptionEvent",
        "clauseText": "the Carrier shall be entitled ... to discharge the Goods or "
                      "any part of them at a port or place selected by the Carrier, "
                      "or to carry them back to the port of loading ... to deliver "
                      "them to the destination via alternate route(s) and/or "
                      "mode(s) of transport at the risk and expense of the Merchant."}),
    ("CLAUSE_7B", "ContractClause", {
        "clauseRef": "7(B)", "clauseTitle": "추가 비용 상환과 유치권",
        "clauseEffect": "유치권",
        "coversEventClass": "DisruptionEvent",
        "clauseText": "The Merchant shall reimburse the Carrier forthwith upon "
                      "demand for all extra freight, charges, and costs and "
                      "expenses incurred ... and the Carrier shall have a lien "
                      "upon the Goods to that extent."}),
    # 이 조항 하나가 사건 유형 열거의 원천이다. 5종에 모두 건다.
    ("CLAUSE_7C_WAR", "ContractClause", {
        "clauseRef": "7(C)", "clauseTitle": "열거 사유 — 전쟁·적대행위",
        "clauseEffect": "재량조치",
        "coversEventClass": "ArmedConflict",
        "clauseText": "The situations referred to in subpart (A) above shall "
                      "include ... those caused by the existence or apprehension "
                      "of war, hostilities, riots, civil commotions, or other "
                      "disturbances."}),
    ("CLAUSE_7C_CLOSURE", "ContractClause", {
        "clauseRef": "7(C)", "clauseTitle": "열거 사유 — 항만·항로 폐쇄 및 통상 제한",
        "clauseEffect": "재량조치",
        "coversEventClass": "RegulatoryRestriction",
        "clauseText": "closure of, obstacle in, or danger to any port or seaway; "
                      "blockage, prohibition, or restriction on commerce or "
                      "trading; quarantine, sanitary, or other similar "
                      "regulations or restrictions."}),
    ("CLAUSE_7C_LABOR", "ContractClause", {
        "clauseRef": "7(C)", "clauseTitle": "열거 사유 — 쟁의행위",
        "clauseEffect": "재량조치",
        "coversEventClass": "PortStrike",
        "clauseText": "strikes, lockouts, or other labor troubles whether partial "
                      "or general and whether or not involving employees of the "
                      "Carrier or its Subcontractors."}),
    ("CLAUSE_7C_CONGESTION", "ContractClause", {
        "clauseRef": "7(C)", "clauseTitle": "열거 사유 — 항만 적체",
        "clauseEffect": "재량조치",
        "coversEventClass": "PortCongestion",
        "clauseText": "congestion of port, sea terminal, or similar place; "
                      "shortage, absence, or obstacles of labor or facilities for "
                      "loading, discharge, delivery, or other handling of the Goods."}),
    ("CLAUSE_7C_WEATHER", "ContractClause", {
        "clauseRef": "7(C)", "clauseTitle": "열거 사유 — 기상·항행 장애",
        "clauseEffect": "재량조치",
        "coversEventClass": "WeatherDisruption",
        "clauseText": "bad weather, shallow water, ice, landslip, or other "
                      "obstacles to navigation or carriage."}),
    ("CLAUSE_16", "ContractClause", {
        "clauseRef": "16", "clauseTitle": "화재 면책",
        "clauseEffect": "면책",
        "coversEventClass": "MaritimeAccident",
        "clauseText": "The Carrier shall not be responsible for any loss of or "
                      "damage to the Goods arising or resulting from fire ... "
                      "unless caused recklessly and with knowledge by the Carrier "
                      "that such loss would probably result."}),
    ("CLAUSE_17", "ContractClause", {
        "clauseRef": "17", "clauseTitle": "정부 명령과 비상사태",
        "clauseEffect": "추가정산",
        "coversEventClass": ["RegulatoryRestriction", "ArmedConflict"],
        "clauseText": "If by reason of or in compliance with, any such orders ... "
                      "the Vessel does not proceed to the port or ports originally "
                      "designated, the Vessel may proceed to any other port ... and "
                      "there discharge the Goods ... the Carrier shall be entitled "
                      "to a reasonable extra compensation and shall have a lien on "
                      "the Goods for such charges."}),
    ("CLAUSE_18", "ContractClause", {
        "clauseRef": "18", "clauseTitle": "체선료·보관료에 대한 유치권",
        "clauseEffect": "유치권",
        "coversEventClass": "PortCongestion",
        "clauseText": "The Carrier shall have a lien on the Goods ... for all "
                      "freight, dead freight, demurrage, detention, general average "
                      "contributions, stevedoring charges, storage, container per "
                      "diem expenses, and any other sums."}),
    ("CLAUSE_19J", "ContractClause", {
        "clauseRef": "19(J)", "clauseTitle": "전쟁위험 할증보험료",
        "clauseEffect": "추가정산",
        "coversEventClass": "ArmedConflict",
        "clauseText": "The Merchant shall be responsible for any additional war "
                      "risks premium arising from the Vessel's call at the named "
                      "discharge port herein which additional premium shall "
                      "constitute a charge due hereunder against the Goods."}),
    ("CLAUSE_20B", "ContractClause", {
        "clauseRef": "20(B)", "clauseTitle": "1년 제척기간",
        "clauseEffect": "청구기한",
        "coversEventClass": "DisruptionEvent",
        "clauseText": "The Carrier shall be discharged from all liability in "
                      "respect of the Goods, including but not limited to liability "
                      "for nondelivery, misdelivery, delay, loss, or damage, unless "
                      "suit is brought within one year after delivery of the Goods "
                      "or the date when the Goods should have been delivered."}),
    ("CLAUSE_22B", "ContractClause", {
        "clauseRef": "22(B)", "clauseTitle": "공동해손 분담",
        "clauseEffect": "공동해손",
        "coversEventClass": "MaritimeAccident",
        "clauseText": "In the event of accident, danger, damage, or disaster before "
                      "or after commencement of the voyage ... the Goods and the "
                      "Merchant shall jointly and severally contribute with the "
                      "Carrier in general average to the payment of any sacrifices, "
                      "loss, or expenses of a general average nature."}),

    ("SRC_SCA", "Source", {"sourceName": "Suez Canal Authority", "sourceTier": 1}),
    ("SRC_REUTERS", "Source", {"sourceName": "Reuters", "sourceTier": 2}),
    ("ART_001", "NewsArticle", {
        "headline": "수에즈운하청, 통항 일시 제한 공지",
        "publishedBy": "SRC_SCA", "publishedAt": "2026-08-05T07:20:00",
        "reportsEvent": "EVT_SUEZ_20260805"}),
    ("ART_002", "NewsArticle", {
        "headline": "수에즈 통항 제한에 아시아-유럽 항로 지연 우려",
        "publishedBy": "SRC_REUTERS", "publishedAt": "2026-08-05T14:05:00",
        "reportsEvent": "EVT_SUEZ_20260805"}),
]


# --------------------------------------------------------------------------
# 그래프 조립
# --------------------------------------------------------------------------

# 값이 개체 참조인지 리터럴인지 판별하기 위한 인덱스
_OBJ_PROP_NAMES = {p.name for p in OBJECT_PROPS}
_DATA_PROP_INDEX = {p.name: p for p in DATA_PROPS}


def _bind(g: Graph) -> None:
    g.bind("pctc", PCTC)
    g.bind("owl", OWL)
    g.bind("dct", DCT)
    g.bind("xsd", XSD)


def _exact_cardinality(g: Graph, cls: URIRef, prop: URIRef) -> None:
    r = BNode()
    g.add((r, RDF.type, OWL.Restriction))
    g.add((r, OWL.onProperty, prop))
    g.add((r, OWL.cardinality, Literal(1, datatype=XSD.nonNegativeInteger)))
    g.add((cls, RDFS.subClassOf, r))


def build_schema(g: Graph) -> None:
    """클래스, 속성, 제약을 그래프에 적재한다."""
    g.add((ONTOLOGY_IRI, RDF.type, OWL.Ontology))
    g.add((ONTOLOGY_IRI, DCT.title, Literal("PCTC 해상운송 교란 진단 온톨로지", lang="ko")))
    g.add((ONTOLOGY_IRI, OWL.versionInfo, Literal(VERSION)))
    g.add((ONTOLOGY_IRI, RDFS.comment, Literal(
        "대응안 제시(Prescriptive) 범위는 의도적으로 제외한다. 탐지-진단까지가 서비스 경계.",
        lang="ko")))

    for c in CLASSES:
        uri = PCTC[c.name]
        g.add((uri, RDF.type, OWL.Class))
        g.add((uri, RDFS.label, Literal(c.label, lang="ko")))
        if c.parent:
            g.add((uri, RDFS.subClassOf, PCTC[c.parent]))
        if c.comment:
            g.add((uri, RDFS.comment, Literal(c.comment, lang="ko")))
        for prop_name in c.exact_one:
            _exact_cardinality(g, uri, PCTC[prop_name])

    for group in DISJOINT_GROUPS:
        node = BNode()
        g.add((node, RDF.type, OWL.AllDisjointClasses))
        members = BNode()
        Collection(g, members, [PCTC[n] for n in group])
        g.add((node, OWL.members, members))

    for p in OBJECT_PROPS:
        uri = PCTC[p.name]
        g.add((uri, RDF.type, OWL.ObjectProperty))
        g.add((uri, RDFS.label, Literal(p.label, lang="ko")))
        if p.functional:
            g.add((uri, RDF.type, OWL.FunctionalProperty))
        if p.domain:
            g.add((uri, RDFS.domain, PCTC[p.domain]))
        if p.range:
            g.add((uri, RDFS.range, PCTC[p.range]))
        if p.inverse_of:
            g.add((uri, OWL.inverseOf, PCTC[p.inverse_of]))
        if p.comment:
            g.add((uri, RDFS.comment, Literal(p.comment, lang="ko")))
        if p.chain:
            lst = BNode()
            Collection(g, lst, [PCTC[n] for n in p.chain])
            g.add((uri, OWL.propertyChainAxiom, lst))

    for d in DATA_PROPS:
        uri = PCTC[d.name]
        g.add((uri, RDF.type, OWL.DatatypeProperty))
        g.add((uri, RDFS.label, Literal(d.label, lang="ko")))
        if d.functional:
            g.add((uri, RDF.type, OWL.FunctionalProperty))
        if d.inverse_functional:
            g.add((uri, RDF.type, OWL.InverseFunctionalProperty))
        if d.domain:
            g.add((uri, RDFS.domain, PCTC[d.domain]))
        g.add((uri, RDFS.range, d.range))
        if d.comment:
            g.add((uri, RDFS.comment, Literal(d.comment, lang="ko")))

    for name, label, comment in PROPAGATION_TYPES:
        uri = PCTC[name]
        g.add((uri, RDF.type, PCTC.PropagationType))
        g.add((uri, RDFS.label, Literal(label, lang="ko")))
        g.add((uri, RDFS.comment, Literal(comment, lang="ko")))


def _typed_literal(prop_name: str, value) -> Literal:
    """
    데이터 속성 선언에 맞춰 리터럴을 만든다.

    주의: xsd:string 은 datatype 을 붙이지 않는다.
    RDF 1.1 에서 평문 리터럴과 xsd:string 은 같은 값이지만, 일부 엔진(rdflib 포함)은
    BGP 매칭 시 이를 구분한다. 이후 단계에서 LLM 이 생성한 SPARQL 은
    `"active"` 처럼 평문으로 쓸 가능성이 높으므로, 데이터 쪽을 평문으로 맞춘다.
    """
    d = _DATA_PROP_INDEX.get(prop_name)
    if d is None or d.range == XSD.string:
        return Literal(value)
    return Literal(value, datatype=d.range)


def build_instances(g: Graph) -> None:
    """샘플 인스턴스를 적재한다."""
    for name, cls, props in INSTANCES:
        subj = PCTC[name]
        g.add((subj, RDF.type, PCTC[cls]))
        for prop_name, value in props.items():
            if prop_name == "label":
                g.add((subj, RDFS.label, Literal(value, lang="ko")))
                continue
            values = value if isinstance(value, list) else [value]
            for v in values:
                if prop_name in _OBJ_PROP_NAMES:
                    g.add((subj, PCTC[prop_name], PCTC[v]))
                else:
                    g.add((subj, PCTC[prop_name], _typed_literal(prop_name, v)))


# --------------------------------------------------------------------------
# 속성 체인 수동 전개
#   rdflib 에는 OWL 추론기가 없다. Protege(HermiT)나 GraphDB 를 쓸 때는
#   불필요하지만, 파이썬만으로 파이프라인을 돌릴 때를 위해 최소 전개를 제공한다.
#   그래프에 선언된 owl:propertyChainAxiom 을 읽어 일반적으로 처리한다.
# --------------------------------------------------------------------------

def materialize_subclass_types(g: Graph) -> int:
    """
    rdf:type 을 상위 클래스까지 전개한다.

    왜 필요한가:
      SUEZ 는 Canal 로 선언되고 Canal ⊑ Chokepoint 이지만, rdflib 에는
      RDFS 추론이 없어 `?x a pctc:Chokepoint` 가 매칭되지 않는다.
      쿼리마다 `a/rdfs:subClassOf*` 를 쓰면 해결되지만, 이후 단계에서
      LLM 이 SPARQL 을 생성할 때 매번 속성 경로를 정확히 쓰리라 기대하기
      어렵다. 데이터 쪽에서 미리 전개해 두는 편이 안전하다.
    """
    added = 0
    # 상위 클래스 전이 폐포
    parents: dict[URIRef, set[URIRef]] = {}
    for sub, sup in g.subject_objects(RDFS.subClassOf):
        if isinstance(sup, URIRef):
            parents.setdefault(sub, set()).add(sup)

    def ancestors(cls: URIRef, seen: set | None = None) -> set:
        seen = seen or set()
        out = set()
        for p in parents.get(cls, ()):
            if p in seen:
                continue
            seen.add(p)
            out.add(p)
            out |= ancestors(p, seen)
        return out

    for subj, cls in list(g.subject_objects(RDF.type)):
        if not isinstance(cls, URIRef):
            continue
        for anc in ancestors(cls):
            if anc == OWL.Class:
                continue
            if (subj, RDF.type, anc) not in g:
                g.add((subj, RDF.type, anc))
                added += 1
    return added


def materialize_property_chains(g: Graph) -> int:
    """선언된 모든 속성 체인을 전개한다. 추가된 트리플 수를 반환."""
    added = 0
    for prop, chain_node in g.subject_objects(OWL.propertyChainAxiom):
        chain = list(Collection(g, chain_node))
        if not chain:
            continue
        # 체인 시작점 집합
        frontier = {s: {s} for s in set(g.subjects(chain[0], None))}
        for step in chain:
            nxt = {}
            for origin, current in frontier.items():
                reached = set()
                for node in current:
                    reached.update(g.objects(node, step))
                if reached:
                    nxt[origin] = reached
            frontier = nxt
        for origin, targets in frontier.items():
            for t in targets:
                if (origin, prop, t) not in g:
                    g.add((origin, prop, t))
                    added += 1
    return added


# --------------------------------------------------------------------------
# 검증
# --------------------------------------------------------------------------

# E2 계열이 '요충지에 닿는가'를 판정하는 공통 조건.
#
# 두 방식을 인정한다: 요충지를 직접 때리거나(수에즈 통항 제한), 그 요충지를
# 품은 해역을 때리거나(홍해 상선 피격). 후자를 인정하지 않으면 실제 보도의
# 상당수가 기각된다 — 측정: 수집 20건 중 홍해 표기가 3건이었고, 언론은
# 요충지 이름 대신 해역 이름을 쓰는 쪽이 더 흔하다.
#
# 해역을 무조건 인정하는 게 아니라 **요충지를 품은 해역만** 인정한다는 점이
# 중요하다. 이 조건이 없으면 '해역이면 다 통과'가 되어 E2 가 무력해진다.
_TOUCHES_CHOKEPOINT = """
          ?event pctc:affects ?geo .
          { ?geo a pctc:Chokepoint }
          UNION
          { ?geo a pctc:SeaArea ; pctc:containsChokepoint ?cp }"""

VALIDATION_QUERIES: dict[str, str] = {
    "E2 경로위기인데 요충지를 경유하지 않는 사건": f"""
        PREFIX pctc: <http://example.org/pctc#>
        SELECT ?event WHERE {{
          ?event pctc:belongsToCluster ?c .
          ?c pctc:hasPropagationType pctc:RouteCrisis .
          FILTER NOT EXISTS {{{_TOUCHES_CHOKEPOINT}
          }}
        }}""",
    # 위 규칙은 클러스터를 경유해야만 검사한다. 추출로 새로 생긴 사건은
    # 아직 어느 클러스터에도 속하지 않는 것이 정상이므로, 그대로 두면
    # '경로위기라고 분류됐는데 항만을 때리는 신규 사건'이 검사망을 빠져나간다.
    # 사건에 직접 붙은 전파유형도 같은 기준으로 본다.
    "E2b 사건에 직접 붙은 경로위기인데 요충지를 경유하지 않음": f"""
        PREFIX pctc: <http://example.org/pctc#>
        SELECT ?event WHERE {{
          ?event a pctc:DisruptionEvent ;
                 pctc:hasPropagationType pctc:RouteCrisis .
          FILTER NOT EXISTS {{{_TOUCHES_CHOKEPOINT}
          }}
        }}""",
    "기항 순번이 없는 PortCall": """
        PREFIX pctc: <http://example.org/pctc#>
        SELECT ?pc WHERE {
          ?pc a pctc:PortCall .
          FILTER NOT EXISTS { ?pc pctc:sequenceOrder ?o }
        }""",
    "확신 수준이 없는 Voyage": """
        PREFIX pctc: <http://example.org/pctc#>
        SELECT ?v WHERE {
          ?v a pctc:Voyage .
          FILTER NOT EXISTS { ?v pctc:certaintyLevel ?c }
        }""",
    "구간 순번과 대응하는 기항이 없는 항차": """
        PREFIX pctc: <http://example.org/pctc#>
        SELECT ?voyage ?legOrder WHERE {
          ?voyage pctc:follows ?route .
          ?route pctc:hasLeg ?leg .
          ?leg pctc:legOrder ?legOrder ; pctc:hasTransit ?t .
          FILTER NOT EXISTS {
            ?pc pctc:partOfVoyage ?voyage ; pctc:sequenceOrder ?legOrder
          }
        }""",
}


def validate(g: Graph) -> list[str]:
    """위반 사항 목록을 반환한다. 빈 리스트면 통과."""
    problems = []
    for name, q in VALIDATION_QUERIES.items():
        rows = list(g.query(q))
        if rows:
            items = ", ".join(str(r[0]).split("#")[-1] for r in rows)
            problems.append(f"[{name}] {len(rows)}건: {items}")
    return problems


# --------------------------------------------------------------------------
# 엔트리포인트
# --------------------------------------------------------------------------

def build(schema_only: bool = False, materialize: bool = True) -> Graph:
    g = Graph()
    _bind(g)
    build_schema(g)
    if not schema_only:
        build_instances(g)
        if materialize:
            n1 = materialize_subclass_types(g)
            n2 = materialize_property_chains(g)
            print(f"  하위클래스 타입 전개: {n1} 트리플 추가")
            print(f"  속성 체인 전개: {n2} 트리플 추가")
    return g


def main() -> None:
    ap = argparse.ArgumentParser(description="PCTC 온톨로지 빌더")
    ap.add_argument("--out", default=str(paths.ONTOLOGY_TTL),
                    help="출력 TTL 경로")
    ap.add_argument("--schema-only", action="store_true", help="인스턴스 제외")
    ap.add_argument("--no-materialize", action="store_true",
                    help="속성 체인 전개 생략 (외부 추론기 사용 시)")
    args = ap.parse_args()

    print(f"PCTC 온톨로지 v{VERSION} 빌드")
    g = build(schema_only=args.schema_only, materialize=not args.no_materialize)

    print(f"  클래스 {len(CLASSES)} / 객체속성 {len(OBJECT_PROPS)} / "
          f"데이터속성 {len(DATA_PROPS)}")
    print(f"  전체 트리플 {len(g)}")

    if not args.schema_only:
        problems = validate(g)
        if problems:
            print("  검증 위반:")
            for p in problems:
                print(f"    - {p}")
        else:
            print("  검증 통과")

    g.serialize(destination=args.out, format="turtle")
    print(f"  저장: {args.out}")


if __name__ == "__main__":
    main()
