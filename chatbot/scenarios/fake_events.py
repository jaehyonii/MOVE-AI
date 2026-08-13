"""
가짜 교란 사건 오버레이

목적: 뉴스 수집/LLM 추출이 없는 상태에서 하류(템플릿 -> 게이트 -> 보고서)가
끝까지 도는지 검증하기 위한 합성 데이터. 실데이터가 아니다.

설계 원칙
  - `build_ontology.build()` 는 건드리지 않는다. 오버레이는 **별도 Graph** 에
    적재한 뒤 `apply_to()` 로 합친다. 베이스 그래프는 그대로 재사용 가능하다.
  - 인스턴스 선언 형식은 `build_ontology.INSTANCES` 와 동일한
    `(개체명, 클래스, 속성 dict)` 튜플이다. 나중에 이 데이터를 진짜
    INSTANCES 로 승격하거나, 반대로 LLM 추출 결과를 같은 형식으로 흘려보낼 때
    변환 코드가 필요 없도록 맞췄다.
  - 리터럴 타입 판별은 `build_ontology._typed_literal()` 을 그대로 재사용한다.
    같은 로직을 복제하면 평문 리터럴 규칙(xsd:string 은 datatype 없이)이
    두 곳에서 어긋날 수 있고, 그 어긋남은 조용히 쿼리 미매칭으로만 드러난다.

시나리오 시각축은 베이스 샘플(2026-07 ~ 08 항차 2개)에 맞췄다.
"""

from __future__ import annotations

from typing import NamedTuple

from rdflib import Graph, RDFS, Literal

import build_ontology as bo


# --------------------------------------------------------------------------
# 가짜 사건 선언 (형식은 build_ontology.INSTANCES 와 동일)
# --------------------------------------------------------------------------

FAKE_INSTANCES: list[tuple[str, str, dict]] = [

    # --- 사건 1: 부산항 파업 -------------------------------------------
    # 베이스 네트워크에 부산항이 없으므로 항만 개체부터 만든다.
    # 이 사건은 요충지가 아닌 '항만'을 때리므로, 요충지 통과 기반 템플릿에서는
    # 노출 항차가 잡히지 않는다. 그 '결과 없음' 경로도 하류 검증 대상이다.
    ("PORT_KRPUS", "Port", {
        "hasLocode": "KRPUS", "placeName": "부산항",
        "hasAlias": ["Busan", "Port of Busan", "부산신항"],
        "maxDraft": 17.0, "locatedIn": "KR"}),

    ("CLUSTER_KRLABOR", "CrisisCluster", {
        "label": "한국 항만 노사분규",
        "clusterId": "CL-KRLABOR-001",
        "clusterKeyword": ["부산항", "파업", "항만노조", "Busan", "strike"],
        # 항만 처리능력 제약이므로 RouteCrisis 가 아니다.
        # (RouteCrisis 로 달면 E2 게이트가 정당하게 위반을 잡는다)
        "hasPropagationType": "ShippingSystemCrisis",
        "lifecycleState": "active",
        "clusterStart": "2026-08-08T00:00:00"}),

    ("EVT_KRPUS_20260810", "PortStrike", {
        "label": "부산항 항만노조 부분파업",
        # 미매칭 로그가 지목한 축약형. 정식 명칭만으로는 '부산항 파업'이
        # 닿지 못했다(eval/unmatched_alias.jsonl).
        "hasAlias": ["부산항 파업", "부산 파업", "Busan port strike"],
        "belongsToCluster": "CLUSTER_KRLABOR",
        "affects": "PORT_KRPUS",
        "eventStart": "2026-08-10T00:00:00",
        "eventEnd": "2026-08-17T00:00:00",
        "eventStatus": "ongoing"}),

    # --- 사건 2: 말라카 해협 통항 제한 ----------------------------------
    # 베이스의 MALACCA(Strait) 를 재사용한다. 창을 08-01 ~ 08-04 로 잡으면
    # VOY_2026_0142 만 노출된다(0138 의 말라카 통과 예상은 07-26).
    # 수에즈 사건이 0138 을 잡는 것과 반대 방향이라 템플릿 파라미터가
    # 실제로 결과를 갈라놓는지 확인할 수 있다.
    ("CLUSTER_MALACCA", "CrisisCluster", {
        "label": "말라카 해협 통항 통제",
        "clusterId": "CL-MALACCA-001",
        "clusterKeyword": ["말라카", "말라카해협", "Malacca", "통항 제한"],
        "hasPropagationType": "RouteCrisis",
        "relatedChokepoint": "MALACCA",
        "lifecycleState": "active",
        "clusterStart": "2026-08-01T00:00:00"}),

    ("EVT_MALACCA_20260801", "RegulatoryRestriction", {
        "label": "말라카 해협 통항 제한",
        "hasAlias": ["말라카 제한", "말라카 통항 통제",
                     "Malacca transit restriction"],
        "belongsToCluster": "CLUSTER_MALACCA",
        "affects": "MALACCA",
        "eventStart": "2026-08-01T00:00:00",
        "eventEnd": "2026-08-04T00:00:00",
        "eventStatus": "ongoing"}),

    # --- 사건 3: 홍해 상선 피격 -----------------------------------------
    # 요충지가 아니라 **해역**을 때리는 사건이다. 보도는 거의 항상 이 단위로
    # 쓰이고(수집분 20건 중 홍해 표기가 3건), 노출 판정은 요충지 통과로
    # 이뤄지므로 RED_SEA -> containsChokepoint -> {SUEZ, BABELMANDEB} 를
    # 타고 가야 항차에 닿는다. 그 경로가 실제로 작동하는지 확인하는 자리다.
    ("CLUSTER_REDSEA_ATTACK", "CrisisCluster", {
        "label": "홍해 상선 피격",
        "clusterId": "CL-REDSEA-002",
        "clusterKeyword": ["홍해", "Red Sea", "피격", "attack", "Houthi"],
        "hasPropagationType": "RouteCrisis",
        "relatedChokepoint": ["BABELMANDEB", "SUEZ"],
        "lifecycleState": "active",
        "clusterStart": "2026-08-10T00:00:00"}),

    ("EVT_REDSEA_20260810", "ArmedConflict", {
        "label": "홍해 상선 피격",
        "hasAlias": ["홍해 피격", "홍해 공격", "Red Sea attack"],
        "belongsToCluster": "CLUSTER_REDSEA_ATTACK",
        "affects": "RED_SEA",
        "hasPropagationType": "RouteCrisis",
        "eventStart": "2026-08-10T00:00:00",
        "eventEnd": "2026-08-16T00:00:00",
        "eventStatus": "ongoing"}),

    # --- 증거(기사/출처) ------------------------------------------------
    ("SRC_BPA", "Source", {"sourceName": "Busan Port Authority", "sourceTier": 1}),
    ("SRC_MPA", "Source", {
        "sourceName": "Maritime and Port Authority of Singapore", "sourceTier": 1}),
    ("SRC_YONHAP", "Source", {"sourceName": "연합뉴스", "sourceTier": 2}),

    ("ART_101", "NewsArticle", {
        "headline": "부산항만공사, 노조 부분파업에 따른 하역 지연 안내",
        "publishedBy": "SRC_BPA", "publishedAt": "2026-08-10T08:30:00",
        "reportsEvent": "EVT_KRPUS_20260810"}),
    ("ART_102", "NewsArticle", {
        "headline": "부산항 파업 이틀째, 컨테이너·완성차 선적 차질",
        "publishedBy": "SRC_YONHAP", "publishedAt": "2026-08-11T11:00:00",
        "reportsEvent": "EVT_KRPUS_20260810"}),
    ("ART_103", "NewsArticle", {
        "headline": "말라카 해협 일부 구간 통항 제한 시행",
        "publishedBy": "SRC_MPA", "publishedAt": "2026-08-01T06:15:00",
        "reportsEvent": "EVT_MALACCA_20260801"}),
    ("ART_104", "NewsArticle", {
        "headline": "말라카 통항 제한에 아시아-유럽 항로 운항 일정 조정",
        "publishedBy": "SRC_YONHAP", "publishedAt": "2026-08-02T09:40:00",
        "reportsEvent": "EVT_MALACCA_20260801"}),
]


# --------------------------------------------------------------------------
# 음성 대조군 (negative control)
#   게이트가 '항상 통과'하는 게 아니라 실제로 위반을 잡아내는지 확인하기 위한
#   의도적 결함 데이터. 기본 시나리오에는 포함하지 않는다.
#   결함: RouteCrisis 클러스터에 속하면서 요충지가 아닌 항만만 때리는 사건 -> E2 위반
# --------------------------------------------------------------------------

NEGATIVE_CONTROL_INSTANCES: list[tuple[str, str, dict]] = [
    ("CLUSTER_BROKEN", "CrisisCluster", {
        "label": "[음성대조군] 잘못 분류된 경로위기",
        "clusterId": "CL-BROKEN-001",
        "hasPropagationType": "RouteCrisis",
        "lifecycleState": "emerging",
        "clusterStart": "2026-08-09T00:00:00"}),
    ("EVT_BROKEN_20260809", "PortCongestion", {
        "label": "[음성대조군] 요충지 없는 경로위기 사건",
        "belongsToCluster": "CLUSTER_BROKEN",
        "affects": "PORT_KRPUS",          # Chokepoint 가 아니다 -> E2 가 잡아야 한다
        "eventStart": "2026-08-09T00:00:00",
        "eventEnd": "2026-08-20T00:00:00",
        "eventStatus": "ongoing"}),
]


# 보고서 대상으로 순회할 사건 목록 (URI 로컬명)
FAKE_EVENT_URIS: list[str] = [
    "EVT_MALACCA_20260801",
    "EVT_KRPUS_20260810",
]


# --------------------------------------------------------------------------
# 적재 / 병합
# --------------------------------------------------------------------------

def load_instances(g: Graph, instances: list[tuple[str, str, dict]]) -> None:
    """
    선언 테이블을 그래프에 적재한다.

    `build_ontology.build_instances()` 는 모듈 전역 INSTANCES 만 읽으므로
    임의 테이블을 넣을 수 없다. 로직은 동일하되 인자로 받도록만 바꿨고,
    리터럴 타입 판별과 객체속성 판별은 build_ontology 의 것을 그대로 쓴다.
    """
    for name, cls, props in instances:
        subj = bo.PCTC[name]
        g.add((subj, bo.RDF.type, bo.PCTC[cls]))
        for prop_name, value in props.items():
            if prop_name == "label":
                g.add((subj, RDFS.label, Literal(value, lang="ko")))
                continue
            values = value if isinstance(value, list) else [value]
            for v in values:
                if prop_name in bo._OBJ_PROP_NAMES:
                    g.add((subj, bo.PCTC[prop_name], bo.PCTC[v]))
                else:
                    g.add((subj, bo.PCTC[prop_name],
                           bo._typed_literal(prop_name, v)))


def build_overlay(include_negative_control: bool = False) -> Graph:
    """가짜 사건만 담긴 별도 그래프를 만든다. 스키마는 들어있지 않다."""
    g = Graph()
    bo._bind(g)
    load_instances(g, FAKE_INSTANCES)
    if include_negative_control:
        load_instances(g, NEGATIVE_CONTROL_INSTANCES)
    return g


class OverlayResult(NamedTuple):
    graph: Graph
    subclass_added: int
    chain_added: int


def apply_to(base: Graph, include_negative_control: bool = False) -> OverlayResult:
    """
    베이스 그래프 + 오버레이를 합친 새 그래프를 반환한다. 베이스는 변형하지 않는다.

    합친 뒤 전개를 다시 돌리는 이유: 오버레이 그래프에는 스키마(subClassOf,
    propertyChainAxiom)가 없어 단독으로는 전개할 수 없다. 병합 후에야
    PortStrike ⊑ DisruptionEvent 같은 전개가 가능해진다.
    전개 함수들은 이미 존재하는 트리플을 건너뛰므로 재실행이 안전하다.
    """
    merged = Graph()
    bo._bind(merged)
    for triple in base:
        merged.add(triple)
    for triple in build_overlay(include_negative_control):
        merged.add(triple)

    n1 = bo.materialize_subclass_types(merged)
    n2 = bo.materialize_property_chains(merged)
    return OverlayResult(merged, n1, n2)
