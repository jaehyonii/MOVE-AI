"""
선단 확장 오버레이 — 극동-지중해 항로

**합성 데이터다.** 선박명·항차번호·기항 시각은 지어낸 값이며 실제 운항
정보가 아니다. 규모감만 공개 자료에 맞췄다: 현대글로비스가 2026년 투입한
최대 선형이 1만800 CEU 급이고, PCTC 선대를 2030년 128척까지 늘린다고
발표했다. 베이스 샘플의 6,500~7,000 CEU 선박 2척에 1만800 CEU 급 1척을
더해 선형 구성을 실제와 비슷하게 만든다.

이 오버레이가 필요한 이유는 규모감이 아니라 **망 구조**다. 베이스 항로
(ROUTE_FEA1)가 통과를 선언한 요충지는 말라카와 수에즈 둘뿐이라,
바브엘만데브·홍해 사건이 그래프에 들어와도 어떤 항차와도 이어지지 않았다.
실제 수집된 기사 20건 중 상당수가 바로 그 지역 보도였는데도 그렇다.
극동-유럽 항로가 수에즈를 지나면서 바브엘만데브를 안 지날 수는 없으므로,
이건 데이터의 빈칸이지 판정의 결함이 아니었다.

베이스 INSTANCES 를 고치지 않고 오버레이로 두는 이유: `run_cq.py` 의
B4 과탐지 비교(v0.1 2건 -> v0.2 1건)가 베이스 시나리오에 맞춰져 있다.
거기에 구간을 끼워 넣으면 그 수치가 조용히 바뀌어, 온톨로지 개선의 근거로
쓰던 비교가 무의미해진다.
"""

from __future__ import annotations

from rdflib import Graph

import build_ontology as bo
from scenarios.fake_events import load_instances

FLEET_INSTANCES: list[tuple[str, str, dict]] = [

    # --- 신규 기항지 ---------------------------------------------------
    ("IT", "Country", {"placeName": "이탈리아"}),
    ("PORT_ITGOA", "Port", {
        "hasLocode": "ITGOA", "placeName": "제노바항",
        "hasAlias": ["Genoa", "Genova", "제노바"],
        "maxDraft": 15.0, "locatedIn": "IT"}),
    ("MKT_EU_SOUTH", "Market", {
        "placeName": "남유럽 판매시장",
        "hasAlias": ["남유럽", "Southern Europe"]}),

    # --- 극동-지중해 항로 ----------------------------------------------
    # 말라카 -> 바브엘만데브 -> 수에즈. 세 요충지를 한 항로가 모두 지난다는
    # 것이 이 항로를 넣는 이유다. 홍해 사건은 바브엘만데브와 수에즈를
    # 동시에 품으므로(RED_SEA containsChokepoint), 해역 단위 보도가
    # 항차까지 닿는지 확인할 수 있는 유일한 경로이기도 하다.
    ("LANE_FE_MED", "TradeLane", {"placeName": "극동-지중해"}),
    ("ROUTE_FEM1", "Route", {
        "label": "극동-지중해 완성차 노선 FEM1",
        "belongsToLane": "LANE_FE_MED",
        "hasLeg": ["LEG_FEM1_1", "LEG_FEM1_2"]}),

    ("LEG_FEM1_1", "RouteLeg", {
        "legOrder": 1, "fromPort": "PORT_KRUSN", "toPort": "PORT_SGSIN",
        "legDistanceNm": 2650, "plannedDurationDays": 9}),
    ("LEG_FEM1_2", "RouteLeg", {
        "legOrder": 2, "fromPort": "PORT_SGSIN", "toPort": "PORT_ITGOA",
        "legDistanceNm": 6400, "plannedDurationDays": 19,
        "hasTransit": ["TR_FEM1_MALACCA", "TR_FEM1_BAB", "TR_FEM1_SUEZ"]}),

    # 통과 오프셋은 구간 출항(ETD) 기준 정수 시간이다. 소수 일 대신 정수
    # 시간으로 두는 건 형변환 회피 규칙(CLAUDE.md rdflib 함정 3).
    ("TR_FEM1_MALACCA", "ChokepointTransit", {
        "atChokepoint": "MALACCA", "transitOffsetHours": 24,
        "transitWindowHours": 24, "transitShare": 1.0}),
    ("TR_FEM1_BAB", "ChokepointTransit", {
        "atChokepoint": "BABELMANDEB", "transitOffsetHours": 264,
        "transitWindowHours": 36, "transitShare": 1.0}),
    ("TR_FEM1_SUEZ", "ChokepointTransit", {
        "atChokepoint": "SUEZ", "transitOffsetHours": 336,
        "transitWindowHours": 36, "transitShare": 1.0}),

    # --- 선박 ----------------------------------------------------------
    # 1만800 CEU 급. 공개 자료의 최대 선형에 맞춘 것이며 선박명은 합성이다.
    ("VSL_GLV003", "PCTC", {
        "imoNumber": "9876545", "vesselName": "AURORA CROSSING",
        "ceuCapacity": 10800, "designDraft": 12.4}),

    # --- 항차 ----------------------------------------------------------
    # 싱가포르 출항 08-01 06:00 기준
    #   바브엘만데브 통과 예상 = +264h -> 08-12 06:00
    #   수에즈       통과 예상 = +336h -> 08-15 06:00
    # 수집된 실제 홍해·바브엘만데브 사건(08-10~08-11)과 겹치는 구간이다.
    ("VOY_2026_0151", "Voyage", {
        "voyageId": "0151E", "follows": "ROUTE_FEM1", "performedBy": "VSL_GLV003",
        "departureDate": "2026-07-21T11:00:00",
        "plannedArrivalDate": "2026-08-20T07:00:00",
        "certaintyLevel": "estimated"}),
    ("PC_0151_1", "PortCall", {
        "partOfVoyage": "VOY_2026_0151", "callsAt": "PORT_KRUSN",
        "sequenceOrder": 1,
        "plannedEta": "2026-07-20T05:00:00", "plannedEtd": "2026-07-21T11:00:00"}),
    ("PC_0151_2", "PortCall", {
        "partOfVoyage": "VOY_2026_0151", "callsAt": "PORT_SGSIN",
        "sequenceOrder": 2,
        "plannedEta": "2026-07-31T09:00:00", "plannedEtd": "2026-08-01T06:00:00"}),
    ("PC_0151_3", "PortCall", {
        "partOfVoyage": "VOY_2026_0151", "callsAt": "PORT_ITGOA",
        "sequenceOrder": 3,
        "plannedEta": "2026-08-20T07:00:00"}),

    ("CGO_0151_A", "Cargo", {
        "cargoType": "완성차 - 전기차", "estimatedUnits": 6200,
        "loadedAt": "PC_0151_1", "dischargedAt": "PC_0151_3",
        "destinedFor": "MKT_EU_SOUTH", "certaintyLevel": "estimated"}),
    ("CGO_0151_B", "Cargo", {
        "cargoType": "완성차 - 내연기관", "estimatedUnits": 2400,
        "loadedAt": "PC_0151_1", "dischargedAt": "PC_0151_3",
        "destinedFor": "MKT_EU_SOUTH", "certaintyLevel": "estimated"}),
]


def apply_to(base: Graph) -> Graph:
    """베이스에 선단 오버레이를 얹은 새 그래프. 베이스는 변형하지 않는다."""
    merged = Graph()
    bo._bind(merged)
    for triple in base:
        merged.add(triple)
    load_instances(merged, FLEET_INSTANCES)
    # 병합 후에야 전개가 가능하다 — 오버레이 단독에는 스키마가 없다.
    bo.materialize_subclass_types(merged)
    bo.materialize_property_chains(merged)
    return merged
