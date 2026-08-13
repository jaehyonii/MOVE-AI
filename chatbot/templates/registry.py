"""
파라미터화된 SPARQL 템플릿 레지스트리

`run_cq.QUERIES` 의 형태(키 / 설명 / SPARQL 문자열)를 그대로 따르되,
하드코딩된 URI(`pctc:VOY_2026_0138`, `pctc:SUEZ`)를 파라미터로 바꿨다.

파라미터 삽입 규칙 — 위반하면 조용히 인젝션 경로가 된다:
  1. 파라미터는 URI 로컬명만 받는다. 전체 IRI 도, 리터럴도 받지 않는다.
  2. 삽입 전 구문 검증: `^[A-Za-z][A-Za-z0-9_]*$`.
     `>`, 공백, `}` 가 통과할 수 없어야 f-string 삽입이 문법적으로 안전해진다.
  3. 삽입 전 화이트리스트 검증: `ASK { pctc:<name> a pctc:<ExpectedClass> }`.
     그래프에 존재하고 기대 타입이어야 한다. 구문만 막으면 '존재하지 않는
     개체로 조용히 0건'이 나오는데, 이건 "영향 없음"과 구분되지 않아 더 위험하다.
  4. 검증에 쓰는 클래스명은 `build_ontology.CLASSES` 에 있어야 한다.
     오타난 기대 클래스는 ASK 를 항상 false 로 만들어 템플릿을 죽인 채 방치한다.

주의: 3번의 ASK 는 rdf:type 을 직접 본다. 즉 하위클래스 전개
(`materialize_subclass_types`)가 끝난 그래프여야 `SUEZ a pctc:Chokepoint` 가 참이 된다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from rdflib import Graph

import build_ontology as bo
from run_cq import PREFIXES, TRANSIT_TIME_BLOCK
from templates import derive as derivers

# 로컬명 구문 규칙. 삽입 안전성의 1차 방어선.
_LOCAL_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

_KNOWN_CLASSES = {c.name for c in bo.CLASSES}


# --------------------------------------------------------------------------
# 향후 전망 템플릿 2종이 공유하는 조각
#
# 항차 하나짜리와 선대 전체짜리는 `VALUES ?voyage` 한 줄만 다르다. 두 벌로
# 적어두면 한쪽만 고쳐지는 날이 오고, 그때 '전체는 잡히는데 개별은 안 잡힌다'
# 같은 조용한 불일치가 생긴다.
# --------------------------------------------------------------------------

_OUTLOOK_NOTE = (
    "**이미 확인된 사건**이 아직 지나지 않은 통과 지점에 걸리는 경우만 "
    "계산했다(기준 시각 {as_of}). 앞으로 새로 일어날 사건은 포함되지 않으며, "
    "이 시스템은 사건의 발생 가능성을 추정하지 않는다 — 여기 없다는 것은 "
    "'안전하다'가 아니라 '지금 그래프에 있는 사건 중에는 걸리는 게 없다'는 뜻이다."
)

_OUTLOOK_COLUMNS = ["voyageId", "vesselName", "chokeName", "transitTime", "ee",
                    "eventLabel", "seq", "portName", "eta", "cargoType",
                    "units", "destName"]

_OUTLOOK_DERIVED = ["voyageId", "vesselName", "eventLabel", "chokeName",
                    "transitTime", "delayHours", "issue", "portName", "eta",
                    "revisedEta", "cargoType", "units", "destName", "certainty"]


def _outlook_sparql(voyage_filter: str) -> str:
    """
    자산 -> 통과 지점 -> 사건 방향의 조인. 사건은 파라미터가 아니라 변수다.

    `DELAY_BY_EVENT` 와 조인 구조가 같다(해역 경유 UNION 포함). 다른 점은
    `?event` 를 고정하지 않는다는 것뿐이고, 미래 필터는 SPARQL 이 아니라
    `derive` 에서 건다 — 시각 비교를 쿼리 문자열에 f-string 으로 끼워넣으면
    기준 시각이 파라미터 검증을 우회하는 인젝션 지점이 된다.
    """
    return f"""
        SELECT ?voyageId ?vesselName ?chokeName ?transitTime ?ee ?eventLabel
               ?seq ?portName ?eta ?cargoType ?units ?destName WHERE {{
          {voyage_filter}
          ?voyage pctc:voyageId ?voyageId ; pctc:performedBy ?vessel .
          ?vessel pctc:vesselName ?vesselName .
          ?event a pctc:DisruptionEvent ;
                 rdfs:label ?eventLabel ;
                 pctc:affects ?geo ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
          {{ ?geo a pctc:Chokepoint . BIND(?geo AS ?choke) }}
          UNION
          {{ ?geo a pctc:SeaArea ; pctc:containsChokepoint ?choke }}
          ?choke pctc:placeName ?chokeName .
          {TRANSIT_TIME_BLOCK}
          FILTER( (?transitTime - ?winDur) <= ?ee && (?transitTime + ?winDur) >= ?es )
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
        }} ORDER BY ?voyageId ?seq"""


class ParameterError(ValueError):
    """파라미터가 구문/화이트리스트 검증을 통과하지 못했다."""


@dataclass
class TemplateDef:
    title: str
    # 파라미터명 -> 기대 클래스명 (build_ontology.CLASSES 의 name)
    params: dict[str, str]
    sparql: str
    columns: list[str] = field(default_factory=list)
    # 이 템플릿을 언제 고르는가. 라우터가 LLM 프롬프트에 그대로 주입하는 문장이라
    # 'X 를 묻는 질문'처럼 질문 쪽 표현으로 쓴다. 의도 설명이 여기 한 곳에만
    # 있어야 프롬프트와 템플릿이 어긋나지 않는다.
    when: str = ""
    # SPARQL 결과 행에 붙는 결정론적 후처리(templates/derive.py).
    # 시각 산술처럼 SPARQL 에서 하면 엔진 의존이 되는 계산만 여기로 뺀다.
    # 판정이 아니라 산술이라는 선이 지켜져야 한다 — 조건 분기로 위험도를
    # 매기는 코드가 들어오면 그건 권고 로직이 서술 계층에 새어든 것이다.
    derive: Callable[[list[dict]], list[dict]] | None = None
    # derive 를 거친 뒤의 출력 컬럼. 비어 있으면 columns 를 그대로 쓴다.
    derived_columns: list[str] = field(default_factory=list)
    # 이 템플릿의 답변에 항상 붙는 각주. 표만 보고는 알 수 없는 **계산의
    # 전제**를 적는 자리다(권고나 해석을 적는 자리가 아니다).
    # `{as_of}` 는 기준 시각으로 치환된다.
    note: str = ""

    @property
    def output_columns(self) -> list[str]:
        """보고서가 렌더링할 최종 컬럼. SPARQL 프로젝션과 다를 수 있다."""
        return self.derived_columns or self.columns


TEMPLATES: dict[str, TemplateDef] = {

    # ---------------------------------------------------------------
    # EXPOSURE 스타일: 요충지 -> 노출 항차
    #   run_cq 의 "EXPOSURE" 를 요충지 파라미터로 일반화하고,
    #   집계 대신 항차 단위 행으로 펼쳤다(보고서에서 항차별로 서술해야 하므로).
    # ---------------------------------------------------------------
    "EXPOSURE_BY_CHOKEPOINT": TemplateDef(
        title="요충지 기준 노출 항차",
        params={"chokepoint": "Chokepoint"},
        sparql=f"""
        SELECT ?voyageId ?vesselName ?chokeName ?eventLabel
               ?etd ?transitTime (SUM(?units) AS ?unitsTotal) WHERE {{
          VALUES ?choke {{ pctc:%(chokepoint)s }}
          ?choke a pctc:Chokepoint ; pctc:placeName ?chokeName .
          ?event pctc:affects ?choke ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee ;
                 rdfs:label ?eventLabel .
          {TRANSIT_TIME_BLOCK}
          FILTER( (?transitTime - ?winDur) <= ?ee && (?transitTime + ?winDur) >= ?es )
          ?voyage pctc:voyageId ?voyageId ; pctc:performedBy ?vessel .
          ?vessel pctc:vesselName ?vesselName .
          OPTIONAL {{
            ?cargoPc pctc:partOfVoyage ?voyage .
            ?cargo pctc:dischargedAt ?cargoPc ; pctc:estimatedUnits ?units .
          }}
        }}
        GROUP BY ?voyageId ?vesselName ?chokeName ?eventLabel ?etd ?transitTime
        ORDER BY ?transitTime""",
        columns=["voyageId", "vesselName", "chokeName", "eventLabel",
                 "etd", "transitTime", "unitsTotal"],
        when="특정 요충지(운하·해협)가 막히면 어느 항차가 걸리는지 '목록'을 "
             "묻는 질문. '수에즈 막히면 우리 배 뭐가 걸려?' 처럼 **지점 이름만** "
             "나오고 사건 이름은 나오지 않는다. 질문에 사건 이름('○○ 통항 제한', "
             "'○○ 파업')이 등장하면 이 템플릿이 아니라 사건 기준 템플릿을 쓴다.",
    ),

    # ---------------------------------------------------------------
    # FULL 스타일: 사건 -> (노출 항차) -> 화물 -> 수요지
    #   run_cq 의 "FULL" 에서 클러스터 상태 하드코딩("active")을 제거하고
    #   사건 URI 를 파라미터로 받는다. 상태 필터를 뺀 이유는 게이트가
    #   판정할 몫이지 템플릿이 조용히 걸러낼 몫이 아니기 때문이다.
    # ---------------------------------------------------------------
    "IMPACT_PATH_BY_EVENT": TemplateDef(
        title="사건 기준 영향 경로 (사건 -> 화물 -> 수요지)",
        params={"event": "DisruptionEvent"},
        sparql=f"""
        SELECT ?voyageId ?transitTime ?seq ?portName ?eta
               ?cargoType ?units ?destName ?certainty WHERE {{
          VALUES ?event {{ pctc:%(event)s }}
          ?event pctc:affects ?choke ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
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
                   pctc:destinedFor ?dest ;
                   pctc:certaintyLevel ?certainty .
            ?dest pctc:placeName ?destName .
          }}
        }} ORDER BY ?voyageId ?seq""",
        columns=["voyageId", "transitTime", "seq", "portName", "eta",
                 "cargoType", "units", "destName", "certainty"],
        when="이미 식별된 '사건'을 기준으로 파급 범위를 묻는 질문. 질문에 사건 "
             "이름이 나오고('말라카 해협 통항 제한', '부산항 파업'), '어디까지 "
             "영향이 가?', '여파가 어디까지야?' 처럼 **범위**를 묻는다. "
             "지연 시각이나 납기를 묻는 게 아니라 후속 기항·화물·수요지의 "
             "'목록'이 답이다.",
    ),

    # ---------------------------------------------------------------
    # 지연 전파: 사건 -> 노출 항차 -> 최소 지연 -> 후속 기항/인도
    #
    # 요충지를 직접 때리는 사건뿐 아니라 '요충지를 품은 해역' 사건도 받는다
    # (홍해 피격 보도가 그렇다). 어느 요충지를 통해 걸렸는지는 chokeName 으로
    # 드러나므로, 해역 경유로 잡힌 건인지 독자가 판별할 수 있다.
    # ---------------------------------------------------------------
    "DELAY_BY_EVENT": TemplateDef(
        title="사건에 따른 항차 지연 하한선과 후속 영향",
        params={"event": "DisruptionEvent"},
        sparql=f"""
        SELECT ?voyageId ?vesselName ?chokeName ?transitTime ?ee
               ?seq ?portName ?eta ?cargoType ?units ?destName WHERE {{
          VALUES ?event {{ pctc:%(event)s }}
          ?event pctc:affects ?geo ;
                 pctc:eventStart ?es ; pctc:eventEnd ?ee .
          {{ ?geo a pctc:Chokepoint . BIND(?geo AS ?choke) }}
          UNION
          {{ ?geo a pctc:SeaArea ; pctc:containsChokepoint ?choke }}
          ?choke pctc:placeName ?chokeName .
          {TRANSIT_TIME_BLOCK}
          FILTER( (?transitTime - ?winDur) <= ?ee && (?transitTime + ?winDur) >= ?es )
          ?voyage pctc:voyageId ?voyageId ; pctc:performedBy ?vessel .
          ?vessel pctc:vesselName ?vesselName .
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
        }} ORDER BY ?voyageId ?seq""",
        columns=["voyageId", "vesselName", "chokeName", "transitTime", "ee",
                 "seq", "portName", "eta", "cargoType", "units", "destName"],
        derive=derivers.delay_propagation,
        derived_columns=["voyageId", "vesselName", "chokeName", "delayHours",
                         "issue", "portName", "eta", "revisedEta",
                         "cargoType", "units", "destName", "certainty"],
        when="사건 때문에 우리 배가 '얼마나' 늦는지, 후속 기항과 인도가 언제로 "
             "밀리는지 묻는 질문. '수에즈 막히면 며칠 늦어?', '납기 언제로 "
             "밀려?' 처럼 지연·시각·납기를 묻는 경우.",
    ),

    # ---------------------------------------------------------------
    # 사건 유형 -> 걸리는 운송약관 조항
    #
    # '무슨 문제가 생기냐'에 대해 우리가 만든 위험도 점수 대신 화주·운송인이
    # 이미 합의해 둔 문서를 인용한다. 조항 선택은 coversEventClass 매칭이라
    # 결정론적이고, 근거는 원문 발췌로 함께 나간다.
    # ---------------------------------------------------------------
    "CONTRACT_RISK_BY_EVENT": TemplateDef(
        title="사건 유형에 걸리는 운송약관 조항",
        params={"event": "DisruptionEvent"},
        sparql="""
        SELECT DISTINCT ?eventLabel ?clauseRef ?clauseTitle ?clauseEffect
                        ?clauseText WHERE {
          VALUES ?event { pctc:%(event)s }
          ?event rdfs:label ?eventLabel ; a ?type .
          ?clause a pctc:ContractClause ;
                  pctc:coversEventClass ?type ;
                  pctc:clauseRef ?clauseRef ;
                  pctc:clauseTitle ?clauseTitle ;
                  pctc:clauseEffect ?clauseEffect ;
                  pctc:clauseText ?clauseText .
        } ORDER BY ?clauseRef""",
        columns=["eventLabel", "clauseRef", "clauseTitle", "clauseEffect",
                 "clauseText"],
        when="사건이 나면 계약상·비용상 무슨 문제가 걸리는지 묻는 질문. "
             "'이러면 우리가 뭘 물어내?', '책임 어떻게 돼?', '추가 비용 "
             "생기나?' 처럼 운임·보험료·면책·유치권을 묻는 경우.",
    ),

    # ---------------------------------------------------------------
    # 향후 전망: 자산 -> (아직 안 지난 통과 지점) -> 걸리는 사건 -> 지연
    #
    # 방향이 뒤집힌 템플릿이다. 위의 사건 기준 템플릿들은 사용자가 사건을
    # 지목해야 답이 나오지만, 실무 질문은 대개 자산 쪽에서 온다
    # ("이 배 앞으로 괜찮아?"). 같은 조인을 반대로 타면 되므로 새 추론이
    # 아니라 **기존 계산의 부분집합**이다 — 필터 하나(기준 시각)만 더 있다.
    # ---------------------------------------------------------------
    "OUTLOOK_BY_VOYAGE": TemplateDef(
        title="항차에 앞으로 닿는 사건과 최소 지연",
        params={"voyage": "Voyage"},
        sparql=_outlook_sparql("VALUES ?voyage { pctc:%(voyage)s }"),
        columns=_OUTLOOK_COLUMNS,
        derive=derivers.outlook_propagation,
        derived_columns=_OUTLOOK_DERIVED,
        note=_OUTLOOK_NOTE,
        when="특정 항차·선박에 **앞으로** 무슨 문제가 생길 수 있는지 묻는 질문. "
             "질문에 항차 번호(예: 0151E)나 선박명이 나오고, 사건 이름은 "
             "나오지 않으며 '앞으로', '괜찮아?', '문제 생길까?', '위험 없어?' "
             "처럼 향후 영향을 묻는다. 기항 일정만 묻는 게 아니라 교란 노출을 "
             "묻는 경우다.",
    ),

    "FLEET_OUTLOOK": TemplateDef(
        title="선대 전체에 앞으로 닿는 사건과 최소 지연",
        params={},
        sparql=_outlook_sparql(""),
        columns=_OUTLOOK_COLUMNS,
        derive=derivers.outlook_propagation,
        derived_columns=_OUTLOOK_DERIVED,
        note=_OUTLOOK_NOTE,
        when="대상을 지목하지 않고 선대 전체의 향후 영향을 묻는 질문. "
             "'우리 배들 앞으로 무슨 문제 생겨?', '지금 사건들이 우리 운항에 "
             "어떻게 걸려?' 처럼 사건이 항차·화물·납기에 **닿는 결과**를 "
             "묻는다. 사건 자체의 목록만 묻는 ACTIVE_EVENTS 와 구분된다.",
    ),

    # ---------------------------------------------------------------
    # 보고서 헤더용 - 사건 요약
    # ---------------------------------------------------------------
    "EVENT_SUMMARY": TemplateDef(
        title="사건 요약",
        params={"event": "DisruptionEvent"},
        sparql="""
        SELECT ?eventLabel ?observedType ?targetName ?eventStart ?eventEnd
               ?eventStatus ?clusterLabel ?lifecycleState ?propType WHERE {
          VALUES ?event { pctc:%(event)s }
          ?event rdfs:label ?eventLabel ;
                 pctc:affects ?target ;
                 pctc:eventStart ?eventStart ;
                 pctc:eventEnd ?eventEnd ;
                 pctc:eventStatus ?eventStatus .
          ?target pctc:placeName ?targetName .
          ?event a ?observedType .
          ?observedType rdfs:subClassOf pctc:DisruptionEvent .
          OPTIONAL {
            ?event pctc:belongsToCluster ?cluster .
            ?cluster rdfs:label ?clusterLabel ; pctc:lifecycleState ?lifecycleState .
            OPTIONAL { ?cluster pctc:hasPropagationType ?propType }
          }
        }""",
        columns=["eventLabel", "observedType", "targetName", "eventStart",
                 "eventEnd", "eventStatus", "clusterLabel", "lifecycleState",
                 "propType"],
        when="특정 사건 자체의 개요(유형·기간·상태·클러스터)를 묻는 질문. "
             "영향 범위가 아니라 '그 사건이 뭐냐'를 묻는 경우.",
    ),

    # ---------------------------------------------------------------
    # 보고서 근거 섹션용 - 사건을 보도한 기사
    # ---------------------------------------------------------------
    "EVIDENCE_BY_EVENT": TemplateDef(
        title="사건 근거 기사",
        params={"event": "DisruptionEvent"},
        sparql="""
        SELECT ?headline ?sourceName ?sourceTier ?publishedAt
               ?articleUrl ?evidenceQuote WHERE {
          ?article pctc:reportsEvent pctc:%(event)s ;
                   pctc:headline ?headline ;
                   pctc:publishedAt ?publishedAt ;
                   pctc:publishedBy ?source .
          ?source pctc:sourceName ?sourceName ; pctc:sourceTier ?sourceTier .
          OPTIONAL { ?article pctc:articleUrl ?articleUrl }
          OPTIONAL { ?article pctc:evidenceQuote ?evidenceQuote }
        } ORDER BY ?sourceTier ?publishedAt""",
        columns=["headline", "sourceName", "sourceTier", "publishedAt",
                 "articleUrl", "evidenceQuote"],
        when="특정 사건의 근거 기사·출처를 묻는 질문. '뭘 보고 그렇게 판단했냐'.",
    ),

    # ---------------------------------------------------------------
    # run_cq 의 B1 을 요충지 파라미터로 일반화.
    # 시간축이 없는 정적 질의라 사건과 무관하게 '망 구조'를 묻는 데 쓴다.
    # ---------------------------------------------------------------
    "ROUTES_BY_CHOKEPOINT": TemplateDef(
        title="요충지를 경유하는 항로",
        params={"chokepoint": "Chokepoint"},
        sparql="""
        SELECT ?chokeName ?routeLabel ?laneName WHERE {
          VALUES ?choke { pctc:%(chokepoint)s }
          ?choke a pctc:Chokepoint ; pctc:placeName ?chokeName .
          ?route pctc:transitsChokepoint ?choke ; rdfs:label ?routeLabel .
          OPTIONAL { ?route pctc:belongsToLane ?lane . ?lane pctc:placeName ?laneName }
        } ORDER BY ?routeLabel""",
        columns=["chokeName", "routeLabel", "laneName"],
        when="특정 요충지를 어느 '항로'가 지나는지 묻는 질문. 사건이나 시점과 "
             "무관한 망 구조 질의이며, 항차 단위 노출을 묻는 게 아니다.",
    ),

    # ---------------------------------------------------------------
    # run_cq 의 B5. 항차 URI 를 파라미터로 받는다.
    # ---------------------------------------------------------------
    "PORTCALLS_BY_VOYAGE": TemplateDef(
        title="항차의 기항 일정",
        params={"voyage": "Voyage"},
        sparql="""
        SELECT ?voyageId ?seq ?portName ?locode ?eta ?etd WHERE {
          VALUES ?voyage { pctc:%(voyage)s }
          ?voyage pctc:voyageId ?voyageId .
          ?pc pctc:partOfVoyage ?voyage ;
              pctc:sequenceOrder ?seq ;
              pctc:callsAt ?port ;
              pctc:plannedEta ?eta .
          ?port pctc:placeName ?portName ; pctc:hasLocode ?locode .
          OPTIONAL { ?pc pctc:plannedEtd ?etd }
        } ORDER BY ?seq""",
        columns=["voyageId", "seq", "portName", "locode", "eta", "etd"],
        when="특정 항차의 기항 순서와 입·출항 예정 시각을 묻는 질문. "
             "질문에 항차 번호(예: 0138E)가 나온다.",
    ),

    # ---------------------------------------------------------------
    # run_cq 의 B6. 항차 파라미터화.
    # ---------------------------------------------------------------
    "CARGO_BY_VOYAGE": TemplateDef(
        title="항차에 실린 화물과 최종 수요지",
        params={"voyage": "Voyage"},
        sparql="""
        SELECT ?voyageId ?cargoType ?units ?portName ?destName ?certainty WHERE {
          VALUES ?voyage { pctc:%(voyage)s }
          ?voyage pctc:voyageId ?voyageId .
          ?pc pctc:partOfVoyage ?voyage ; pctc:callsAt ?port .
          ?cargo pctc:dischargedAt ?pc ;
                 pctc:cargoType ?cargoType ;
                 pctc:estimatedUnits ?units ;
                 pctc:destinedFor ?dest ;
                 pctc:certaintyLevel ?certainty .
          ?port pctc:placeName ?portName .
          ?dest pctc:placeName ?destName .
        } ORDER BY ?portName""",
        columns=["voyageId", "cargoType", "units", "portName",
                 "destName", "certainty"],
        when="특정 항차가 무슨 화물을 어디에 내리는지 묻는 질문. "
             "질문에 항차 번호가 나오고 화물·대수·수요지를 묻는 경우.",
    ),

    # ---------------------------------------------------------------
    # 수요지 -> 요충지 역방향 조회. "우리 북유럽 물량은 어디를 지나오나".
    # ---------------------------------------------------------------
    "CHOKEPOINTS_BY_DESTINATION": TemplateDef(
        title="수요지 물량이 통과하는 요충지",
        params={"destination": "DemandPoint"},
        sparql="""
        SELECT ?destName ?chokeName ?voyageId ?units ?certainty WHERE {
          VALUES ?dest { pctc:%(destination)s }
          ?dest a pctc:DemandPoint ; pctc:placeName ?destName .
          ?cargo pctc:destinedFor ?dest ;
                 pctc:estimatedUnits ?units ;
                 pctc:certaintyLevel ?certainty ;
                 pctc:dischargedAt ?pc .
          ?pc pctc:partOfVoyage ?voyage .
          ?voyage pctc:voyageId ?voyageId ; pctc:follows ?route .
          ?route pctc:transitsChokepoint ?choke .
          ?choke pctc:placeName ?chokeName .
        } ORDER BY ?chokeName ?voyageId""",
        columns=["destName", "chokeName", "voyageId", "units", "certainty"],
        when="특정 수요지(판매시장·공장)로 가는 물량이 어느 요충지를 지나는지 "
             "묻는 역방향 질문. '우리 북유럽 물량 어디 지나와?'",
    ),

    # ---------------------------------------------------------------
    # 파라미터 없는 템플릿. 라우터가 '개체를 못 뽑았다'와 '개체가 필요 없다'를
    # 구분할 수 있어야 하므로 하나는 반드시 있어야 한다.
    # ---------------------------------------------------------------
    "ACTIVE_EVENTS": TemplateDef(
        title="현재 파악된 교란 사건 목록",
        params={},
        sparql="""
        SELECT ?eventLabel ?observedType ?targetName ?eventStart ?eventEnd
               ?eventStatus ?clusterLabel ?lifecycleState
               (COUNT(DISTINCT ?source) AS ?sourceCount) WHERE {
          ?event a pctc:DisruptionEvent ;
                 rdfs:label ?eventLabel ;
                 pctc:affects ?target ;
                 pctc:eventStart ?eventStart ;
                 pctc:eventStatus ?eventStatus .
          OPTIONAL { ?event pctc:eventEnd ?eventEnd }
          OPTIONAL { ?event pctc:verificationState ?verificationState }
          FILTER(!BOUND(?verificationState) || ?verificationState = "verified")
          FILTER(?eventStatus != "resolved")
          ?target pctc:placeName ?targetName .
          ?event a ?observedType .
          ?observedType rdfs:subClassOf pctc:DisruptionEvent .
          OPTIONAL {
            ?event pctc:belongsToCluster ?cluster .
            ?cluster rdfs:label ?clusterLabel ; pctc:lifecycleState ?lifecycleState .
          }
          OPTIONAL {
            ?article pctc:reportsEvent ?event ; pctc:publishedBy ?source .
          }
        }
        GROUP BY ?eventLabel ?observedType ?targetName ?eventStart ?eventEnd
                 ?eventStatus ?clusterLabel ?lifecycleState
        ORDER BY DESC(?eventStart)""",
        columns=["eventLabel", "observedType", "targetName", "eventStart",
                 "eventEnd", "eventStatus", "clusterLabel", "lifecycleState",
                 "sourceCount"],
        when="특정 대상을 지목하지 않고 '지금 무슨 일이 있냐'를 묻는 질문. "
             "사건·지연·전망을 묻지 않고 현황만 훑는 경우.",
    ),

    # ===============================================================
    # v0.4 스키마로 열린 템플릿들
    #
    # 위쪽 템플릿이 전부 '사건이 자산에 닿는가'를 보는 데 비해, 아래는
    # **사건이 없어도 성립하는 질문**이다(CQ 마스터 리스트의 L~R군).
    # 매일 이 시스템을 여는 이유와 계속 쓰는 이유가 다르다는 게 그 목록의
    # 출발점이었고, 여기가 '매일 여는 이유' 쪽이다.
    # ===============================================================

    # ---------------------------------------------------------------
    # L2 — 선박 제원 vs 항만 흘수 제약
    #
    # 경계 주의: '이 항만에 들어갈 수 있는 배' 는 사실 조회이고,
    # '그러니 이 배를 보내라' 는 권고다. 판정 컬럼을 적합/초과 두 값으로
    # 제한하고 순위나 추천을 만들지 않는 이유가 그것이다.
    # ---------------------------------------------------------------
    "VESSEL_PORT_FIT": TemplateDef(
        title="항만 흘수 제약 대비 선박 제원",
        params={"port": "Port"},
        sparql="""
        SELECT ?portName ?maxDraft ?vesselName ?designDraft ?loa ?beam
               ?ceuCapacity ?fit WHERE {
          VALUES ?port { pctc:%(port)s }
          ?port a pctc:Port ; pctc:placeName ?portName ; pctc:maxDraft ?maxDraft .
          ?vessel a pctc:PCTC ; pctc:vesselName ?vesselName ;
                  pctc:designDraft ?designDraft .
          OPTIONAL { ?vessel pctc:loa ?loa }
          OPTIONAL { ?vessel pctc:beam ?beam }
          OPTIONAL { ?vessel pctc:ceuCapacity ?ceuCapacity }
          BIND( IF(?designDraft < ?maxDraft, "적합", "흘수 초과") AS ?fit )
        } ORDER BY ?designDraft""",
        columns=["portName", "maxDraft", "vesselName", "designDraft",
                 "loa", "beam", "ceuCapacity", "fit"],
        when="특정 항만에 어느 선박이 흘수상 들어갈 수 있는지 묻는 질문. "
             "'브레머하펜에 우리 배 다 들어가?' 처럼 사건과 무관한 제원 대조다.",
        note="등록된 선박과 항만 최대 흘수만 대조한 결과다. 조위·화물 적재 "
             "상태·터미널 개별 제한은 반영하지 않으며, 어느 배를 배선할지는 "
             "이 시스템이 판단하지 않는다.",
    ),

    # ---------------------------------------------------------------
    # L3 — 요충지 통항 제약
    #
    # 제약값이 등록되지 않은 요충지를 OPTIONAL 로 받아 '제약 미등록'으로
    # 따로 표기한다. 필수 패턴으로 두면 값이 없는 요충지가 통째로 0건이
    # 되는데, 그건 '통과 가능'과 구분되지 않아 가장 위험한 침묵이 된다.
    # ---------------------------------------------------------------
    "CHOKEPOINT_TRANSIT_FIT": TemplateDef(
        title="요충지 통항 제약 대비 선박 제원",
        params={"chokepoint": "Chokepoint"},
        sparql="""
        SELECT ?chokeName ?vesselName ?designDraft ?cpMaxDraft
               ?beam ?cpMaxBeam ?airDraft ?cpMaxAirDraft ?fit WHERE {
          VALUES ?choke { pctc:%(chokepoint)s }
          ?choke a pctc:Chokepoint ; pctc:placeName ?chokeName .
          ?vessel a pctc:PCTC ; pctc:vesselName ?vesselName ;
                  pctc:designDraft ?designDraft ;
                  pctc:beam ?beam ; pctc:airDraft ?airDraft .
          OPTIONAL { ?choke pctc:cpMaxDraft ?cpMaxDraft }
          OPTIONAL { ?choke pctc:cpMaxBeam ?cpMaxBeam }
          OPTIONAL { ?choke pctc:cpMaxAirDraft ?cpMaxAirDraft }
          BIND( IF(!BOUND(?cpMaxDraft) && !BOUND(?cpMaxBeam)
                      && !BOUND(?cpMaxAirDraft),
                   "제약 미등록",
                   IF((!BOUND(?cpMaxDraft)   || ?designDraft <= ?cpMaxDraft)
                   && (!BOUND(?cpMaxBeam)    || ?beam        <= ?cpMaxBeam)
                   && (!BOUND(?cpMaxAirDraft)|| ?airDraft    <= ?cpMaxAirDraft),
                      "적합", "제약 초과")) AS ?fit )
        } ORDER BY ?vesselName""",
        columns=["chokeName", "vesselName", "designDraft", "cpMaxDraft",
                 "beam", "cpMaxBeam", "airDraft", "cpMaxAirDraft", "fit"],
        when="특정 요충지(운하·해협)를 어느 선박이 제원상 통과할 수 있는지 "
             "묻는 질문. 사건이나 시점이 아니라 물리 제약을 묻는 경우.",
        note="'제약 미등록'은 통과 가능하다는 뜻이 아니라 그 요충지의 통항 "
             "제한값이 아직 그래프에 없다는 뜻이다.",
    ),

    # ---------------------------------------------------------------
    # M2 — 화물 범주 취급 제한 충돌
    #   파라미터가 없다. '어느 항차가 걸리나'는 선대 전체를 훑어야 나오고,
    #   항차를 지목하게 만들면 이미 답을 아는 사람만 쓸 수 있는 질의가 된다.
    # ---------------------------------------------------------------
    "CARGO_PORT_RESTRICTION": TemplateDef(
        title="화물 범주 취급 제한에 걸리는 기항",
        params={},
        sparql="""
        SELECT ?voyageId ?portName ?categoryName ?cargoType ?units ?eta WHERE {
          ?cargo pctc:hasCargoCategory ?category ;
                 pctc:dischargedAt ?pc ;
                 pctc:cargoType ?cargoType ;
                 pctc:estimatedUnits ?units .
          ?pc pctc:callsAt ?port ;
              pctc:plannedEta ?eta ;
              pctc:partOfVoyage ?voyage .
          ?voyage pctc:voyageId ?voyageId .
          ?port pctc:placeName ?portName ; pctc:restrictsCategory ?category .
          ?category rdfs:label ?categoryName .
        } ORDER BY ?eta""",
        columns=["voyageId", "portName", "categoryName", "cargoType",
                 "units", "eta"],
        when="화물 종류 때문에 양하 항만에서 걸리는 게 있는지 묻는 질문. "
             "'전기차 물량 못 내리는 항만 있어?' 처럼 사건이 아니라 화물 "
             "속성과 항만 취급 제한의 충돌을 묻는 경우.",
        note="항만이 그 범주를 취급 제한으로 등록한 경우만 나온다. 여기 "
             "없다는 것은 제한이 없다가 아니라 등록된 제한에 걸리는 게 "
             "없다는 뜻이다.",
    ),

    # ---------------------------------------------------------------
    # M6 — 요구 도착일 대비 여유
    # ---------------------------------------------------------------
    "CARGO_BUFFER_BY_VOYAGE": TemplateDef(
        title="항차 화물의 요구 도착일 대비 여유",
        params={"voyage": "Voyage"},
        sparql="""
        SELECT ?voyageId ?cargoType ?units ?portName ?eta ?required
               ?destName WHERE {
          VALUES ?voyage { pctc:%(voyage)s }
          ?voyage pctc:voyageId ?voyageId .
          ?pc pctc:partOfVoyage ?voyage ;
              pctc:callsAt ?port ;
              pctc:plannedEta ?eta .
          ?port pctc:placeName ?portName .
          ?cargo pctc:dischargedAt ?pc ;
                 pctc:cargoType ?cargoType ;
                 pctc:estimatedUnits ?units ;
                 pctc:requiredArrivalDate ?required ;
                 pctc:destinedFor ?dest .
          ?dest pctc:placeName ?destName .
        } ORDER BY ?eta""",
        columns=["voyageId", "cargoType", "units", "portName", "eta",
                 "required", "destName"],
        derive=derivers.cargo_buffer,
        derived_columns=["voyageId", "cargoType", "units", "portName", "eta",
                         "required", "bufferDays", "destName"],
        when="특정 항차 화물이 요구 도착일까지 얼마나 여유가 있는지 묻는 질문. "
             "'0138E 물량 납기 빠듯해?' 처럼 지연 사건이 아니라 계획 자체의 "
             "여유를 묻는 경우.",
        note="계획 입항 예정 기준의 여유이며, 파악된 사건의 지연은 반영하지 "
             "않은 값이다. 음수는 계획 자체가 요구일을 넘긴다는 뜻이다.",
    ),

    # ---------------------------------------------------------------
    # N1/N2 — 항차에 적용되는 규제
    # ---------------------------------------------------------------
    "COMPLIANCE_BY_VOYAGE": TemplateDef(
        title="항차 기항지에 적용되는 규제",
        params={"voyage": "Voyage"},
        sparql="""
        SELECT DISTINCT ?voyageId ?portName ?zoneName ?regName
               ?effectiveFrom ?regulationScope WHERE {
          VALUES ?voyage { pctc:%(voyage)s }
          ?voyage pctc:voyageId ?voyageId .
          ?pc pctc:partOfVoyage ?voyage ; pctc:callsAt ?port .
          ?port pctc:placeName ?portName .
          ?zone pctc:zoneCoversPort ?port ; pctc:zoneName ?zoneName .
          ?reg pctc:appliesInZone ?zone ;
               pctc:regulationName ?regName ;
               pctc:effectiveFrom ?effectiveFrom ;
               pctc:regulationScope ?regulationScope .
        } ORDER BY ?portName ?regName""",
        columns=["voyageId", "portName", "zoneName", "regName",
                 "effectiveFrom", "regulationScope"],
        when="특정 항차가 어느 규제(ECA·EU ETS 등)의 적용을 받는지 묻는 질문. "
             "'0138E에 배출권 걸려?' 처럼 규제·컴플라이언스를 묻는 경우.",
        note="그래프에 등록된 규제 권역과 기항지의 대조 결과다. 실제 준수 "
             "여부나 비용 산정은 이 시스템의 범위 밖이다.",
    ),

    # ---------------------------------------------------------------
    # O4 — 선석 슬롯
    #
    # 이 템플릿의 고유 실패 방식은 '다음 가용 슬롯'이 권고로 읽히는 것이다.
    # 슬롯 목록과 가용 여부까지만 내고, 어느 슬롯을 잡으라는 말은 하지 않는다.
    # ---------------------------------------------------------------
    "BERTH_SLOTS_BY_PORT": TemplateDef(
        title="항만 선석 슬롯 현황",
        params={"port": "Port"},
        sparql="""
        SELECT ?portName ?terminalName ?slotStart ?slotEnd ?slotAvailable
               ?intervalDays ?avgDwellHours WHERE {
          VALUES ?port { pctc:%(port)s }
          ?port a pctc:Port ; pctc:placeName ?portName .
          ?terminal pctc:belongsToPort ?port ; pctc:terminalName ?terminalName .
          ?slot pctc:slotAtTerminal ?terminal ;
                pctc:slotStart ?slotStart ;
                pctc:slotEnd ?slotEnd ;
                pctc:slotAvailable ?slotAvailable .
          OPTIONAL { ?port pctc:berthWindowIntervalDays ?intervalDays }
          OPTIONAL { ?port pctc:avgDwellHours ?avgDwellHours }
        } ORDER BY ?slotStart""",
        columns=["portName", "terminalName", "slotStart", "slotEnd",
                 "slotAvailable", "intervalDays", "avgDwellHours"],
        when="특정 항만의 선석 슬롯이 언제 비는지 묻는 질문. "
             "'브레머하펜 선석 언제 비어?' 처럼 항만 처리 일정을 묻는 경우.",
        note="슬롯 간격은 지연이 선형이 아닌 이유를 설명한다 — 한 슬롯을 "
             "놓치면 다음 슬롯까지 대기한다. 슬롯 배정은 항만·터미널의 "
             "권한이며 이 시스템이 예약하거나 권고하지 않는다.",
    ),

    # ---------------------------------------------------------------
    # H5/J3 — 고객사 기준 조회
    #   조인 방향이 또 한 번 바뀐다. 영업 담당자는 사건도 항차도 아니라
    #   고객사에서 출발해 묻는다.
    # ---------------------------------------------------------------
    "CUSTOMER_BOOKINGS": TemplateDef(
        title="고객사 선적 건과 진행 항차",
        params={"customer": "Customer"},
        sparql="""
        SELECT ?customerName ?lotId ?lotUnits ?cargoType ?voyageId
               ?portName ?eta ?destName WHERE {
          VALUES ?customer { pctc:%(customer)s }
          ?customer pctc:customerName ?customerName .
          ?lot pctc:bookedBy ?customer ;
               pctc:lotId ?lotId ;
               pctc:lotUnits ?lotUnits ;
               pctc:coversCargo ?cargo .
          ?cargo pctc:cargoType ?cargoType ;
                 pctc:dischargedAt ?pc ;
                 pctc:destinedFor ?dest .
          ?pc pctc:callsAt ?port ;
              pctc:plannedEta ?eta ;
              pctc:partOfVoyage ?voyage .
          ?voyage pctc:voyageId ?voyageId .
          ?port pctc:placeName ?portName .
          ?dest pctc:placeName ?destName .
        } ORDER BY ?eta""",
        columns=["customerName", "lotId", "lotUnits", "cargoType",
                 "voyageId", "portName", "eta", "destName"],
        when="특정 고객사의 선적 건이 지금 어느 항차에 실려 있는지 묻는 질문. "
             "'알파 물량 어디 실렸어?' 처럼 고객사에서 출발하는 경우.",
    ),

    # ---------------------------------------------------------------
    # I6 — 통지 이력
    #   자동 송부 금지 원칙 때문에 status 축이 존재한다. 이 템플릿은
    #   그 축을 읽기만 하며, 상태를 바꾸는 경로는 여기 없다.
    # ---------------------------------------------------------------
    "NOTIFICATION_HISTORY": TemplateDef(
        title="고객사 통지 이력",
        params={"customer": "Customer"},
        sparql="""
        SELECT ?customerName ?eventLabel ?voyageId ?notificationStatus
               ?draftedAt ?sentAt ?approvedBy WHERE {
          VALUES ?customer { pctc:%(customer)s }
          ?customer pctc:customerName ?customerName .
          ?noti pctc:notifiedCustomer ?customer ;
                pctc:notifiesAbout ?event ;
                pctc:notificationStatus ?notificationStatus ;
                pctc:draftedAt ?draftedAt .
          ?event rdfs:label ?eventLabel .
          OPTIONAL { ?noti pctc:coversVoyage ?voyage .
                     ?voyage pctc:voyageId ?voyageId }
          OPTIONAL { ?noti pctc:sentAt ?sentAt }
          OPTIONAL { ?noti pctc:approvedBy ?approvedBy }
        } ORDER BY ?draftedAt""",
        columns=["customerName", "eventLabel", "voyageId",
                 "notificationStatus", "draftedAt", "sentAt", "approvedBy"],
        when="특정 고객사에 무엇을 언제 통지했는지 묻는 질문. "
             "'알파에 연락 나갔어?' 처럼 통지 이력·중복 여부를 묻는 경우.",
        note="`pending_approval` 은 초안이 승인 대기 중이라는 뜻이며 아직 "
             "나가지 않았다. 이 시스템은 통지를 자동으로 보내지 않는다.",
    ),

    # ---------------------------------------------------------------
    # I1 — 계획 대비 실제
    # ---------------------------------------------------------------
    "PLAN_VS_ACTUAL_BY_VOYAGE": TemplateDef(
        title="항차 기항의 계획 대비 실제",
        params={"voyage": "Voyage"},
        sparql="""
        SELECT ?voyageId ?seq ?portName ?eta ?actualEta ?etd ?actualEtd WHERE {
          VALUES ?voyage { pctc:%(voyage)s }
          ?voyage pctc:voyageId ?voyageId .
          ?pc pctc:partOfVoyage ?voyage ;
              pctc:sequenceOrder ?seq ;
              pctc:callsAt ?port ;
              pctc:plannedEta ?eta .
          ?port pctc:placeName ?portName .
          OPTIONAL { ?pc pctc:actualEta ?actualEta }
          OPTIONAL { ?pc pctc:plannedEtd ?etd }
          OPTIONAL { ?pc pctc:actualEtd ?actualEtd }
        } ORDER BY ?seq""",
        columns=["voyageId", "seq", "portName", "eta", "actualEta",
                 "etd", "actualEtd"],
        derive=derivers.plan_vs_actual,
        derived_columns=["voyageId", "seq", "portName", "eta", "actualEta",
                         "etaDiffHours", "etd", "actualEtd", "etdDiffHours"],
        when="특정 항차가 계획 대비 실제로 얼마나 밀렸는지 묻는 질문. "
             "'0121E 실제로 얼마나 늦었어?' 처럼 이미 지난 일의 실적을 "
             "묻는 경우. 앞으로의 지연 하한선을 묻는 것과 다르다.",
        note="편차가 비어 있는 기항은 정시가 아니라 실제 시각이 아직 "
             "기록되지 않았다는 뜻이다.",
    ),

    # ---------------------------------------------------------------
    # I4/I7 — 과거 판정 vs 실제
    #
    # 이 프로젝트에서 가장 자기비판적인 템플릿이다. 우리 판정이 맞았는지를
    # 우리 그래프로 되짚는 자리라, 오답을 숨기면 존재 이유가 사라진다.
    # `false_positive` 행이 보이는 게 정상이다.
    # ---------------------------------------------------------------
    "ASSESSMENT_ACCURACY": TemplateDef(
        title="과거 노출 판정과 실제 결과",
        params={},
        sparql="""
        SELECT ?voyageId ?eventLabel ?exposureLevel ?assessedAt
               ?predictedDelayDays ?actualDelayDays ?assessmentOutcome WHERE {
          ?assess a pctc:ExposureAssessment ;
                  pctc:assessedVoyage ?voyage ;
                  pctc:assessedEvent ?event ;
                  pctc:assessedAt ?assessedAt ;
                  pctc:predictedDelayDays ?predictedDelayDays ;
                  pctc:assessmentOutcome ?assessmentOutcome .
          ?voyage pctc:voyageId ?voyageId .
          ?event rdfs:label ?eventLabel .
          OPTIONAL { ?assess pctc:hasExposureLevel ?level .
                     ?level rdfs:label ?exposureLevel }
          OPTIONAL { ?assess pctc:actualDelayDays ?actualDelayDays }
        } ORDER BY ?assessedAt""",
        columns=["voyageId", "eventLabel", "exposureLevel", "assessedAt",
                 "predictedDelayDays", "actualDelayDays", "assessmentOutcome"],
        when="이 시스템의 과거 판정이 실제와 맞았는지 묻는 질문. "
             "'예측 얼마나 맞았어?', '오탐 있었어?' 처럼 성능·정확도를 "
             "묻는 경우.",
        note="`pending` 은 사후 결과가 아직 기록되지 않은 판정이다. "
             "여기 실린 예측값은 지연 하한선이므로, 실제가 더 큰 것은 "
             "계산 전제와 어긋나지 않는다.",
    ),
}


# --------------------------------------------------------------------------
# 파라미터 검증
# --------------------------------------------------------------------------

def _ask_is_a(g: Graph, local_name: str, class_name: str) -> bool:
    """`ASK { pctc:<local_name> a pctc:<class_name> }`"""
    q = (PREFIXES
         + f"ASK {{ pctc:{local_name} a pctc:{class_name} }}")
    return bool(g.query(q).askAnswer)


def validate_param(g: Graph, value: str, expected_class: str) -> str:
    """
    파라미터 1개를 검증하고 안전한 로컬명을 돌려준다.

    실패하면 ParameterError. 조용히 빈 결과를 내지 않는 게 핵심이다 —
    '매칭 실패'와 '영향 없음'이 섞이면 커버리지 지표가 오염된다.
    """
    if expected_class not in _KNOWN_CLASSES:
        raise ParameterError(
            f"기대 클래스 '{expected_class}' 가 build_ontology.CLASSES 에 없다 "
            f"(템플릿 선언 오타로 의심됨)")
    if not isinstance(value, str) or not _LOCAL_NAME.match(value):
        raise ParameterError(
            f"파라미터 '{value!r}' 가 로컬명 구문 규칙을 위반한다 "
            f"(허용: {_LOCAL_NAME.pattern})")
    if not _ask_is_a(g, value, expected_class):
        raise ParameterError(
            f"pctc:{value} 는 그래프에 없거나 pctc:{expected_class} 타입이 아니다")
    return value


def render(g: Graph, key: str, **params: str) -> str:
    """검증을 마친 파라미터로 SPARQL 문자열을 완성한다."""
    if key not in TEMPLATES:
        raise KeyError(f"알 수 없는 템플릿: {key}")
    tpl = TEMPLATES[key]

    missing = set(tpl.params) - set(params)
    extra = set(params) - set(tpl.params)
    if missing or extra:
        raise ParameterError(
            f"[{key}] 파라미터 불일치 - 누락 {sorted(missing)}, 미정의 {sorted(extra)}")

    safe = {name: validate_param(g, params[name], cls)
            for name, cls in tpl.params.items()}
    return PREFIXES + (tpl.sparql % safe)


def run(g: Graph, key: str, **params: str) -> list[dict]:
    """템플릿을 실행해 dict 행 리스트로 돌려준다. 값은 문자열 또는 None."""
    tpl = TEMPLATES[key]
    rows = list(g.query(render(g, key, **params)))
    out = []
    for r in rows:
        out.append({c: (None if r[c] is None else str(r[c])) for c in tpl.columns})
    if tpl.derive:
        out = tpl.derive(out)
    return out
