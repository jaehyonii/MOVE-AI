"""
검색어 자동 도출 (ROADMAP 1.1)

키워드를 코드에 하드코딩하지 않는다. `hasAlias` 값이 곧 검색어이므로
온톨로지가 커지면 수집 범위가 자동으로 넓어진다. 반대로 말하면 표기가
빈약한 개체는 조용히 수집 사각지대가 된다 — `coverage_gaps()` 가 그걸
드러내라고 있다.

가중치는 '무엇을 먼저/많이 가져올까'를 정하는 수집 예산 배분이지 중요도
판정이 아니다. 진행 중인 사건(`lifecycleState = "active"`)의 키워드에
가중치를 주는 이유는 후속 보도를 놓치지 않기 위해서다.

주의: `lifecycleState "active"` 는 평문 리터럴로 매칭한다(ONTOLOGY_GUIDE 4.2).
`"active"^^xsd:string` 으로 쓰면 rdflib 에서 조용히 0건이 된다.
"""

from __future__ import annotations

from dataclasses import dataclass

from rdflib import Graph

from run_cq import PREFIXES

# 가중치. 수집 예산 배분용이며 위기 등급과 무관하다.
W_ACTIVE_CLUSTER = 3.0      # 진행 중 사건의 후속 보도 — 놓치면 안 된다
W_CHOKEPOINT = 2.0          # 경로위기의 주 무대
W_EVENT = 1.5               # 이미 아는 사건의 추가 보도
W_PORT = 1.0


@dataclass(frozen=True)
class SearchTerm:
    term: str
    weight: float
    source: str             # chokepoint | port | cluster | event
    origin: str             # 이 검색어가 나온 개체의 URI 로컬명

    def __lt__(self, other: "SearchTerm") -> bool:
        # 가중치 내림차순, 같으면 표기 사전순
        return (-self.weight, self.term) < (-other.weight, other.term)


# (SPARQL, source 라벨, 가중치). 표기 자리는 클래스마다 다르므로
# 쿼리를 나눠 둔다 — 한 방에 UNION 으로 묶으면 어느 개체에서 나온
# 검색어인지 잃어버리고, 그러면 커버리지 공백을 짚을 수 없다.
_TERM_QUERIES: list[tuple[str, str, float]] = [
    ("""
     SELECT DISTINCT ?origin ?term WHERE {
       ?origin a pctc:Chokepoint .
       { ?origin pctc:hasAlias ?term } UNION { ?origin pctc:placeName ?term }
     }""", "chokepoint", W_CHOKEPOINT),

    ("""
     SELECT DISTINCT ?origin ?term WHERE {
       ?origin a pctc:Port .
       { ?origin pctc:hasAlias ?term } UNION { ?origin pctc:placeName ?term }
     }""", "port", W_PORT),

    ("""
     SELECT DISTINCT ?origin ?term WHERE {
       ?origin a pctc:CrisisCluster ;
               pctc:lifecycleState "active" ;
               pctc:clusterKeyword ?term .
     }""", "cluster", W_ACTIVE_CLUSTER),

    ("""
     SELECT DISTINCT ?origin ?term WHERE {
       ?origin a pctc:DisruptionEvent ; pctc:eventStatus "ongoing" .
       { ?origin pctc:hasAlias ?term } UNION { ?origin rdfs:label ?term }
     }""", "event", W_EVENT),
]


def derive(g: Graph, min_length: int = 2) -> list[SearchTerm]:
    """
    그래프에서 검색어를 뽑는다. 가중치 내림차순으로 정렬해 돌려준다.

    같은 표기가 여러 개체에서 나오면 가장 높은 가중치 하나만 남긴다.
    '수에즈'가 요충지이면서 활성 클러스터 키워드이기도 한 경우가 그렇다.
    """
    best: dict[str, SearchTerm] = {}
    for query, source, weight in _TERM_QUERIES:
        for row in g.query(PREFIXES + query):
            term = str(row[1]).strip()
            if len(term) < min_length:
                continue
            origin = str(row[0]).split("#")[-1]
            candidate = SearchTerm(term, weight, source, origin)
            current = best.get(term.lower())
            if current is None or candidate.weight > current.weight:
                best[term.lower()] = candidate
    return sorted(best.values())


def coverage_gaps(g: Graph) -> list[tuple[str, str]]:
    """
    검색어를 하나도 못 내놓는 개체를 찾는다. (로컬명, 클래스) 목록.

    수집 사각지대 목록이다. 미매칭 로그가 '들어온 걸 못 알아본 것'을
    기록한다면, 이쪽은 '애초에 찾으러 가지도 않은 것'을 기록한다.
    두 지표가 함께 있어야 커버리지를 양방향으로 볼 수 있다.
    """
    q = PREFIXES + """
        SELECT DISTINCT ?x ?cls WHERE {
          VALUES ?cls { pctc:Chokepoint pctc:Port pctc:CrisisCluster }
          ?x a ?cls .
          FILTER NOT EXISTS { ?x pctc:hasAlias ?a }
          FILTER NOT EXISTS { ?x pctc:clusterKeyword ?k }
        }"""
    return sorted((str(r[0]).split("#")[-1], str(r[1]).split("#")[-1])
                  for r in g.query(q))
