"""
기사 -> 구조화 사건 추출 스킬 스펙 (ROADMAP 1.3)

`llm/skills.py`(라우팅)와 같은 구조다. 순수 JSON Schema 본문 + 벤더 어댑터
한 개, enum 은 전부 런타임 도출. 다른 점은 값의 원천이다. 라우팅은
`templates.registry` 에서 뽑지만 추출은 **온톨로지 자체**에서 뽑는다.

    observed_type      <- build_ontology.observed_types()      (DisruptionEvent 하위클래스)
    propagation_type   <- build_ontology.propagation_types()   (PROPAGATION_TYPES)
    certainty_level    <- build_ontology.CERTAINTY_LEVELS
    cluster_hint       <- 그래프의 CrisisCluster 인스턴스        (데이터 의존)

앞의 셋은 스키마 의존이라 그래프 없이도 정해지지만, cluster_hint 는
지금 어떤 위기가 열려 있는지에 따라 달라진다. 그래서 이 모듈의 함수들만
`Graph` 를 받는다.

**LLM 은 URI 를 만들지 않는다**(CLAUDE.md 절대 원칙). 여기서 받는 건
`affected_entity_alias` — 기사에 쓰인 표기 문자열뿐이고, URI 결정은
`mapper.resolve` 의 역조회가 한다.
"""

from __future__ import annotations

from rdflib import Graph

import build_ontology as bo
from run_cq import PREFIXES

TOOL_NAME = "extract_disruption"

TOOL_DESCRIPTION = (
    "뉴스 기사 하나를 완성차 해상운송(PCTC) 교란 사건으로 구조화한다. "
    "관련 없는 기사도 이 함수를 호출해 is_relevant=false 로 보고한다."
)

# cluster_hint 의 '해당 없음' 값. 새 위기는 기존 클러스터에 속하지 않는 것이
# 정상이므로, 빈 문자열이 아니라 명시적 값으로 받는다 — '못 골랐다'와
# '고를 게 없다'를 구분하기 위해서다(llm/models.py 의 NO_ENTITY 와 같은 이유).
NO_CLUSTER = "none"


def observed_types() -> list[str]:
    return bo.observed_types()


def propagation_types() -> list[str]:
    return bo.propagation_types()


def certainty_levels() -> list[str]:
    return list(bo.CERTAINTY_LEVELS)


def cluster_options(g: Graph) -> list[tuple[str, str, str]]:
    """그래프의 위기 클러스터를 (clusterId, 라벨, 수명주기상태) 로 모은다."""
    q = PREFIXES + """
        SELECT ?id ?label ?state WHERE {
          ?c a pctc:CrisisCluster ; pctc:clusterId ?id .
          OPTIONAL { ?c rdfs:label ?label }
          OPTIONAL { ?c pctc:lifecycleState ?state }
        } ORDER BY ?id"""
    return [(str(r[0]), str(r[1] or ""), str(r[2] or "")) for r in g.query(q)]


def cluster_keys(g: Graph) -> list[str]:
    return [cid for cid, _, _ in cluster_options(g)] + [NO_CLUSTER]


def _catalog(g: Graph) -> str:
    """프롬프트용 목록. 설명 원천은 온톨로지 선언 하나뿐이다."""
    lines = ["사건 유형(observed_type):"]
    labels = {c.name: c.label for c in bo.CLASSES}
    for name in observed_types():
        lines.append(f"  - {name}: {labels.get(name, '')}")

    lines.append("\n전파 유형(propagation_type):")
    for name, label, desc in bo.PROPAGATION_TYPES:
        lines.append(f"  - {name}: {label} — {desc}")

    clusters = cluster_options(g)
    lines.append("\n기존 위기 클러스터(cluster_hint):")
    if clusters:
        for cid, label, state in clusters:
            lines.append(f"  - {cid}: {label} [{state}]")
    lines.append(f"  - {NO_CLUSTER}: 위 어디에도 속하지 않는 새로운 위기")
    return "\n".join(lines)


def extraction_schema(g: Graph) -> dict:
    """추출 결과의 파라미터 스키마. 순수 JSON Schema — 벤더 중립이다."""
    return {
        "type": "object",
        "properties": {
            "is_relevant": {
                "type": "boolean",
                "description": (
                    "완성차 해상운송의 항로·항만·통항에 실제로 영향을 줄 수 "
                    "있는 교란 보도인가. 유가 전망, 지역 정세 해설, 기업 실적 "
                    "같은 배경 기사는 false."
                ),
            },
            "observed_type": {
                "type": "string",
                "enum": observed_types(),
                "description": "관측된 교란의 유형. is_relevant 가 true 일 때만 채운다.",
            },
            "affected_entity_alias": {
                "type": "string",
                "description": (
                    "영향을 받는 지리 개체의 표기를 기사에 나온 그대로. "
                    "예: 'Suez Canal', '부산항', 'Strait of Malacca'. "
                    "URI·코드·식별자를 지어내지 말 것. 정규화도 하지 말 것."
                ),
            },
            "event_start": {
                "type": "string",
                "description": (
                    "사건 시작 시각 ISO 8601 (예: 2026-08-05T00:00:00). "
                    "기사에 명시되지 않았으면 **비워 둔다**. 추측하지 말 것 — "
                    "빈 값이면 기사 게재 시각으로 대체된다."
                ),
            },
            "event_end_estimate": {
                "type": "string",
                "description": (
                    "사건 종료 예상 시각 ISO 8601. 기사에 근거가 없으면 비워 둔다."
                ),
            },
            "propagation_type": {
                "type": "string",
                "enum": propagation_types(),
                "description": (
                    "전파 메커니즘. RouteCrisis 는 해협·운하 통항이 제약되는 "
                    "경우에만 쓴다 — 항만 하나의 문제는 ShippingSystemCrisis 다."
                ),
            },
            "cluster_hint": {
                "type": "string",
                "enum": cluster_keys(g),
                "description": (
                    f"이미 알려진 위기 클러스터에 속하면 그 clusterId, "
                    f"아니면 '{NO_CLUSTER}'."
                ),
            },
            "certainty_level": {
                "type": "string",
                "enum": certainty_levels(),
                "description": (
                    "confirmed=당국·운영주체가 확인한 사실, "
                    "estimated=보도가 수치·기간을 추정, "
                    "inferred=기사에 없어 정황으로 추론."
                ),
            },
            "evidence_span": {
                "type": "string",
                "description": (
                    "이 판단의 근거가 된 구절을 기사 원문에서 **그대로** 옮긴다. "
                    "요약하거나 바꿔 쓰지 말 것. 보고서의 모든 문장이 근거를 "
                    "갖게 하는 출발점이다."
                ),
            },
        },
        # is_relevant 와 evidence_span 만 필수다. 나머지를 전부 필수로 두면
        # 무관한 기사에도 사건 유형을 억지로 고르게 되고, 그 값은 분류
        # 정확도 측정을 오염시킨다. 관련 기사에 대한 필수 항목은
        # ExtractionResult 의 모델 검증기가 강제한다.
        "required": ["is_relevant", "evidence_span"],
    }


def to_gemini_declaration(g: Graph) -> dict:
    """Gemini FunctionDeclaration 으로 변환. 벤더 의존은 여기까지다."""
    return {
        "name": TOOL_NAME,
        "description": TOOL_DESCRIPTION,
        "parameters": extraction_schema(g),
    }


def build_system_prompt(g: Graph) -> str:
    """추출용 시스템 프롬프트. 허용값 목록은 온톨로지에서 주입된다."""
    return f"""당신은 완성차 해상운송(PCTC) 교란 진단 시스템의 기사 추출기다.

역할은 기사에서 사실을 **감지하고 표기하는 것**까지다. 영향 판정, 위험도
평가, 대응 권고는 하지 않는다 — 그건 온톨로지 쿼리가 한다.

{_catalog(g)}

규칙:
1. 값은 반드시 위 목록에서 고른다. 새 값을 만들지 않는다.
2. affected_entity_alias 는 기사에 등장한 표기를 그대로 옮긴다. URI, 코드,
   식별자를 추론하거나 지어내지 않는다. '수에즈운하'라고 쓰여 있으면
   '수에즈운하'로 넘긴다 — 매칭은 시스템이 한다.
3. **기사에 없는 것은 비워 둔다.** 특히 날짜가 그렇다. 제목만 주어지는
   경우가 많고, 그때 시작·종료 시각을 지어내면 노출 판정의 시간 창이
   통째로 틀어진다. 빈 값은 정상적인 답이다.
4. evidence_span 은 원문 문자열을 그대로 옮긴다. 요약하지 않는다.
5. 관련 없는 기사는 is_relevant=false 로만 답하고 나머지는 비운다.
   해운 교란처럼 보여도 우리 관심사가 아닌 것들이 있다: 유가·운임 전망,
   지정학 해설, 조선 수주, 기업 실적, 컨테이너 시황 분석.
   실제로 통항·하역·항로가 제약된 사건만 true 다."""
