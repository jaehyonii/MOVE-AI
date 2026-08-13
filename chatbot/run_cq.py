"""
CQ 검증 실행기

build_ontology.py 가 생성한 TTL 을 읽어 CQ 쿼리를 실행하고 결과를 출력한다.
핵심 확인 지점은 [B4-v0.2] 와 [B4-v0.1] 의 차이(과탐지 제거)이다.

사용:
    python run_cq.py                    # 전체 실행
    python run_cq.py --only B4-v0.2     # 특정 쿼리만
    python run_cq.py --list             # 쿼리 목록
"""

from __future__ import annotations

import argparse
import sys

from rdflib import Graph

import paths

PREFIXES = """
PREFIX pctc: <http://example.org/pctc#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd:  <http://www.w3.org/2001/XMLSchema#>
"""

# 통과 예상 시각 계산 블록. 여러 쿼리에서 재사용한다.
TRANSIT_TIME_BLOCK = """
  ?transit pctc:atChokepoint ?choke ;
           pctc:transitOffsetHours ?offset ;
           pctc:transitWindowHours ?window .
  ?leg   pctc:hasTransit ?transit ; pctc:legOrder ?legNo .
  ?route pctc:hasLeg ?leg .
  ?voyage pctc:follows ?route .
  ?startPc pctc:partOfVoyage ?voyage ;
           pctc:sequenceOrder ?legNo ;
           pctc:plannedEtd ?etd .
  BIND( STRDT(CONCAT("PT", STR(?offset), "H"), xsd:dayTimeDuration) AS ?offDur )
  BIND( STRDT(CONCAT("PT", STR(?window), "H"), xsd:dayTimeDuration) AS ?winDur )
  BIND( ?etd + ?offDur AS ?transitTime )
"""

QUERIES: dict[str, tuple[str, str]] = {

    "B1": ("요충지를 경유하는 항로 (속성 체인 추론 확인)", """
        SELECT ?routeLabel WHERE {
          ?route pctc:transitsChokepoint pctc:SUEZ ;
                 rdfs:label ?routeLabel .
        }"""),

    "B3": ("항로에 배선된 선박과 항차", """
        SELECT ?voyageId ?vesselName ?ceu WHERE {
          ?voyage pctc:follows pctc:ROUTE_FEA1 ;
                  pctc:voyageId ?voyageId ;
                  pctc:performedBy ?vessel .
          ?vessel pctc:vesselName ?vesselName ; pctc:ceuCapacity ?ceu .
        } ORDER BY ?voyageId"""),

    "B4-v0.1": ("[구방식] 운항 구간 전체 겹침으로 판정 - 과탐지 포함", """
        SELECT ?voyageId ?dep ?arr WHERE {
          ?event pctc:affects ?choke ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
          ?choke a pctc:Chokepoint .
          ?route pctc:transitsChokepoint ?choke .
          ?voyage pctc:follows ?route ;
                  pctc:voyageId ?voyageId ;
                  pctc:departureDate ?dep ;
                  pctc:plannedArrivalDate ?arr .
          FILTER( ?dep <= ?ee && ?arr >= ?es )
        } ORDER BY ?voyageId"""),

    "B4-v0.2": ("[신방식] 요충지 통과 예상 시각으로 판정 - 정밀", f"""
        SELECT ?voyageId ?vesselName ?chokeName ?etd ?transitTime WHERE {{
          ?event pctc:affects ?choke ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
          ?choke a pctc:Chokepoint ; pctc:placeName ?chokeName .
          {TRANSIT_TIME_BLOCK}
          ?voyage pctc:voyageId ?voyageId ; pctc:performedBy ?vessel .
          ?vessel pctc:vesselName ?vesselName .
          FILTER( (?transitTime - ?winDur) <= ?ee && (?transitTime + ?winDur) >= ?es )
        }} ORDER BY ?transitTime"""),

    "B5": ("노출 항차의 후속 기항 연쇄", """
        SELECT ?seq ?portName ?locode ?eta WHERE {
          ?pc pctc:partOfVoyage pctc:VOY_2026_0138 ;
              pctc:sequenceOrder ?seq ;
              pctc:callsAt ?port ;
              pctc:plannedEta ?eta .
          ?port pctc:placeName ?portName ; pctc:hasLocode ?locode .
        } ORDER BY ?seq"""),

    "B6": ("노출 항차의 화물과 최종 수요지", """
        SELECT ?cargoType ?units ?portName ?destName ?certainty WHERE {
          ?cargo pctc:dischargedAt ?pc ;
                 pctc:cargoType ?cargoType ;
                 pctc:estimatedUnits ?units ;
                 pctc:destinedFor ?dest ;
                 pctc:certaintyLevel ?certainty .
          ?pc pctc:partOfVoyage pctc:VOY_2026_0138 ; pctc:callsAt ?port .
          ?port pctc:placeName ?portName .
          ?dest pctc:placeName ?destName .
        }"""),

    "CLUSTER": ("클러스터 단위 조회 (A5)", """
        SELECT ?clusterLabel ?state ?eventLabel (COUNT(?a) AS ?articles) WHERE {
          ?cluster a pctc:CrisisCluster ;
                   rdfs:label ?clusterLabel ;
                   pctc:lifecycleState ?state .
          ?event pctc:belongsToCluster ?cluster ; rdfs:label ?eventLabel .
          OPTIONAL { ?a pctc:reportsEvent ?event }
        } GROUP BY ?clusterLabel ?state ?eventLabel"""),

    "EXPOSURE": ("노출도 산출 - 위기등급 이원화용", f"""
        SELECT ?chokeName
               (COUNT(DISTINCT ?voyage) AS ?voyages)
               (SUM(?units) AS ?units_total) WHERE {{
          ?event pctc:affects ?choke ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
          ?choke a pctc:Chokepoint ; pctc:placeName ?chokeName .
          {TRANSIT_TIME_BLOCK}
          FILTER( (?transitTime - ?winDur) <= ?ee && (?transitTime + ?winDur) >= ?es )
          ?cargoPc pctc:partOfVoyage ?voyage .
          ?cargo pctc:dischargedAt ?cargoPc ; pctc:estimatedUnits ?units .
        }} GROUP BY ?chokeName"""),

    "FULL": ("관통 검증: 사건 -> 항로 -> 항차 -> 후속기항 -> 화물 -> 수요지", f"""
        SELECT ?clusterLabel ?voyageId ?transitTime ?seq ?portName ?eta
               ?cargoType ?units ?destName WHERE {{
          ?event pctc:belongsToCluster ?cluster ;
                 pctc:affects ?choke ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
          ?cluster rdfs:label ?clusterLabel ; pctc:lifecycleState "active" .
          ?choke a pctc:Chokepoint .
          {TRANSIT_TIME_BLOCK}
          FILTER( (?transitTime - ?winDur) <= ?ee && (?transitTime + ?winDur) >= ?es )
          ?voyage pctc:voyageId ?voyageId .
          ?pc pctc:partOfVoyage ?voyage ;
              pctc:sequenceOrder ?seq ;
              pctc:callsAt ?port ;
              pctc:plannedEta ?eta .
          ?port pctc:placeName ?portName .
          FILTER( ?seq > ?legNo )
          OPTIONAL {{
            ?cargo pctc:dischargedAt ?pc ;
                   pctc:cargoType ?cargoType ;
                   pctc:estimatedUnits ?units ;
                   pctc:destinedFor ?dest .
            ?dest pctc:placeName ?destName .
          }}
        }} ORDER BY ?voyageId ?seq"""),
}


def _short(v) -> str:
    if v is None:
        return "-"
    s = str(v)
    if "#" in s:
        s = s.split("#")[-1]
    return s.replace("T", " ")[:19] if "T" in s and len(s) > 18 else s


def run(g: Graph, key: str) -> int:
    title, body = QUERIES[key]
    rows = list(g.query(PREFIXES + body))
    print(f"\n[{key}] {title}")
    if not rows:
        print("  (결과 없음)")
        return 0
    cols = [str(v) for v in rows[0].labels]
    data = [[_short(r[c]) for c in cols] for r in rows]
    widths = [max(len(c), *(len(d[i]) for d in data)) for i, c in enumerate(cols)]
    print("  " + " | ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("  " + "-+-".join("-" * w for w in widths))
    for d in data:
        print("  " + " | ".join(v.ljust(w) for v, w in zip(d, widths)))
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description="CQ 검증 실행기")
    ap.add_argument("--ttl", default=str(paths.ONTOLOGY_TTL))
    ap.add_argument("--only", help="특정 쿼리 키만 실행")
    ap.add_argument("--list", action="store_true", help="쿼리 목록 출력")
    args = ap.parse_args()

    if args.list:
        for k, (t, _) in QUERIES.items():
            print(f"{k:12s} {t}")
        return

    g = Graph()
    g.parse(args.ttl, format="turtle")
    print(f"로드: {args.ttl} ({len(g)} 트리플)")

    if args.only:
        if args.only not in QUERIES:
            print(f"알 수 없는 키: {args.only}", file=sys.stderr)
            sys.exit(1)
        run(g, args.only)
        return

    counts = {k: run(g, k) for k in QUERIES}

    old, new = counts["B4-v0.1"], counts["B4-v0.2"]
    print("\n" + "=" * 60)
    print(f"B4 판정 비교: v0.1 {old}건 -> v0.2 {new}건 "
          f"(과탐지 {old - new}건 제거)")
    print("=" * 60)


if __name__ == "__main__":
    main()
