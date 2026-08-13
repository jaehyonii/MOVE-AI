"""
키워드 폴백 라우터 (LLM 없이 도는 경로)

이건 LLM 라우터의 대체재가 아니라 **자격증명 없이도 파이프라인이 끝까지
도는지 확인하기 위한 결정적 경로**다. 골든셋 회귀 테스트와 오프라인 데모가
용도이며, 실제 운영 라우팅은 llm/client.py 가 한다.

일부러 멍청하게 유지한다. 여기에 동의어 사전이나 형태소 분석이 붙기 시작하면
LLM 라우터와 두 벌의 의도 분류 로직을 유지하게 되고, 어느 쪽이 틀렸는지
구분할 수 없어진다. 규칙은 '정규식 하나 -> 템플릿 하나'까지만이다.

개체 표기 추출도 마찬가지다. 그래프에 실재하는 표기 목록을 그대로 훑어
질문 문자열에 등장하는지만 본다. 새 표기를 만들어내지 않으므로
LLM 경로와 같은 제약(URI 를 짓지 않는다) 아래 있다.
"""

from __future__ import annotations

import re

from rdflib import Graph

from llm.models import NO_ENTITY, RouteDecision
from mapper.resolve import _name_index, normalize
from templates.registry import TEMPLATES

# (정규식, 템플릿 키). 위에서부터 먼저 맞는 것을 쓴다.
RULES: list[tuple[str, str]] = [
    (r"근거|출처|기사|어디서\s*봤", "EVIDENCE_BY_EVENT"),
    # 향후 전망. 항차 번호가 함께 나오면 개별 항차, 아니면 선대 전체다.
    # 개체 없는 템플릿으로 보내면 질문에 있던 항차 번호가 조용히 버려지므로
    # 번호를 요구하는 규칙을 먼저 둔다.
    (r"\d{4}[A-Z].*(앞으로|괜찮|문제|위험|지연)", "OUTLOOK_BY_VOYAGE"),
    (r"앞으로.*(문제|영향|지연|괜찮|위험)|(문제|영향).*생길", "FLEET_OUTLOOK"),
    (r"어디를?\s*(지나|통과|경유)|어느\s*(요충지|길)", "CHOKEPOINTS_BY_DESTINATION"),
    (r"(기항|일정|스케줄|들르|정박)", "PORTCALLS_BY_VOYAGE"),
    (r"(화물|물량|대수|싣|실린|실려)", "CARGO_BY_VOYAGE"),
    (r"(항로|노선|서비스)\s*(가|는|를|이)?\s*(뭐|무엇|어떤|어느|있)", "ROUTES_BY_CHOKEPOINT"),
    # 사건 이름이 드러난 채로 파급을 묻는 질문은 사건 기준 템플릿으로 보낸다.
    # 아래 '막히면 걸리냐' 규칙보다 먼저 와야 한다 — 사건명에도 '제한'이
    # 들어가므로 순서를 바꾸면 전부 요충지 템플릿으로 빨려간다.
    (r"(통항\s*제한|파업|충돌|사고|적체|규제|사건).*(영향|여파|파급|어디까지)",
     "IMPACT_PATH_BY_EVENT"),
    (r"(막히|폐쇄|통제|제한|봉쇄).*(걸리|밀리|영향|노출)", "EXPOSURE_BY_CHOKEPOINT"),
    (r"영향|여파|파급|밀리", "IMPACT_PATH_BY_EVENT"),
    (r"(무슨|어떤)\s*(일|사건|이슈)|사건\s*(목록|현황)|지금.*(상황|벌어)", "ACTIVE_EVENTS"),
    (r"막히|폐쇄|통제|봉쇄", "EXPOSURE_BY_CHOKEPOINT"),
]


def _find_alias(g: Graph, question: str, expected_class: str) -> str:
    """
    그래프에 실재하는 표기 중 질문에 나타나는 것을 고른다.

    가장 긴 것을 고른다: '수에즈'와 '수에즈 운하'가 모두 걸리면 후자가
    더 구체적이고, 짧은 쪽은 다른 개체의 부분문자열일 수 있다.
    """
    key = normalize(question)
    hits = [name for _, name in _name_index(g, expected_class)
            if normalize(name) and normalize(name) in key]
    return max(hits, key=len) if hits else ""


def route(g: Graph, question: str) -> RouteDecision:
    """질문을 템플릿과 개체 표기로 분해한다. 규칙에 안 걸리면 ACTIVE_EVENTS."""
    template = "ACTIVE_EVENTS"
    evidence = ""
    for pattern, key in RULES:
        m = re.search(pattern, question)
        if m:
            template, evidence = key, m.group(0)
            break

    params = TEMPLATES[template].params
    if not params:
        return RouteDecision(template=template, entity_alias="",
                             entity_kind=NO_ENTITY, evidence_span=evidence,
                             confidence="low", source="keyword")

    expected_class = next(iter(params.values()))
    alias = _find_alias(g, question, expected_class)
    return RouteDecision(
        template=template,
        entity_alias=alias,
        entity_kind=expected_class if alias else NO_ENTITY,
        evidence_span=evidence,
        confidence="low",
        source="keyword",
    )
