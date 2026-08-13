"""
function calling 스킬 스펙

`enum` 값을 하드코딩하지 않는다. 템플릿이 늘면 프롬프트도 자동으로 같이 늘어야
하므로 enum 은 전부 `templates.registry.TEMPLATES` 에서 런타임에 뽑는다.
이 규칙이 이 파일의 존재 이유다.

`entity_kind` 의 enum 도 템플릿들이 실제로 요구하는 기대 클래스 집합에서
유도한다. `build_ontology.CLASSES` 전체(34개)를 넣으면 어느 템플릿도 받지
않는 값을 모델이 고를 수 있게 되고, 그 실패는 매핑 단계까지 가서야 드러난다.

벤더 의존은 `to_gemini_declaration()` 한 곳에 격리한다. 스키마 본문
(`routing_schema()`)은 순수 JSON Schema 라 공급자를 바꿔도 그대로 쓴다.
"""

from __future__ import annotations

from templates.registry import TEMPLATES
from llm.models import NO_ENTITY, SCOPES

TOOL_NAME = "route_question"

TOOL_DESCRIPTION = (
    "사용자의 자연어 질문을 미리 정의된 SPARQL 템플릿 하나와 그 템플릿이 "
    "요구하는 개체 표기로 분해한다. 모든 질문에 대해 이 함수를 호출한다."
)


def template_keys() -> list[str]:
    return sorted(TEMPLATES)


def entity_kinds() -> list[str]:
    """템플릿들이 실제로 요구하는 기대 클래스 집합 + '개체 없음'."""
    kinds = {cls for tpl in TEMPLATES.values() for cls in tpl.params.values()}
    return sorted(kinds) + [NO_ENTITY]


def template_catalog() -> str:
    """템플릿 목록을 프롬프트용 텍스트로. 설명 원천은 TemplateDef.when 하나뿐이다."""
    lines = []
    for key in template_keys():
        tpl = TEMPLATES[key]
        params = ", ".join(f"{n}:{c}" for n, c in tpl.params.items()) or "없음"
        lines.append(f"- {key}\n"
                     f"    무엇: {tpl.title}\n"
                     f"    언제: {tpl.when}\n"
                     f"    필요 개체: {params}")
    return "\n".join(lines)


def routing_schema() -> dict:
    """라우팅 결정의 파라미터 스키마. 순수 JSON Schema — 벤더 중립이다."""
    return {
        "type": "object",
        "properties": {
            "template": {
                "type": "string",
                "enum": template_keys(),
                "description": "질문에 답하기 위해 실행할 템플릿의 키",
            },
            "entity_alias": {
                "type": "string",
                "description": (
                    "질문에 등장한 개체 표기를 원문 그대로. 예: '수에즈', "
                    "'0138E', '북유럽 판매시장'. URI 나 식별자를 지어내지 "
                    "말 것. 개체가 필요 없는 템플릿이면 빈 문자열."
                ),
            },
            "entity_kind": {
                "type": "string",
                "enum": entity_kinds(),
                "description": (
                    f"entity_alias 가 어느 클래스의 개체인지. 고른 템플릿의 "
                    f"'필요 개체' 클래스와 일치해야 한다. 개체가 필요 없으면 "
                    f"'{NO_ENTITY}'."
                ),
            },
            "evidence_span": {
                "type": "string",
                "description": "이 판단의 근거가 된 질문 내 구절을 원문 그대로",
            },
            "confidence": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "템플릿 선택에 대한 확신 수준",
            },
            "scope": {
                "type": "string",
                "enum": list(SCOPES),
                "description": (
                    "이 질문을 답할 수 있는 형태인가. "
                    "answerable=위 템플릿 중 하나로 답이 되는 질문. "
                    "advisory=무엇을 해야 하는지·어느 쪽이 나은지·무엇이 "
                    "가장 급한지처럼 판단이나 권고를 요구하는 질문, 또는 "
                    "아직 일어나지 않은 일의 발생 가능성을 묻는 질문. "
                    "unsupported=진단 질문이 맞지만 합계·평균·비교·기간 "
                    "대비처럼 위 템플릿이 계산하지 못하는 형태. "
                    "irrelevant=해상물류와 무관한 질문."
                ),
            },
        },
        "required": ["template", "entity_alias", "entity_kind",
                     "evidence_span", "confidence", "scope"],
    }


def to_gemini_declaration() -> dict:
    """
    Gemini FunctionDeclaration 으로 변환한다.

    Gemini 의 함수 스키마는 OpenAPI 3.0 부분집합이라 JSON Schema 를 그대로
    넘길 수 없다. 특히 `additionalProperties` 는 지원하지 않으므로
    `routing_schema()` 는 애초에 그 키를 만들지 않는다 —
    여기서 지우는 방식으로 두면 스키마를 확장할 때 조용히 400 이 난다.
    """
    return {
        "name": TOOL_NAME,
        "description": TOOL_DESCRIPTION,
        "parameters": routing_schema(),
    }


def build_system_prompt() -> str:
    """라우팅용 시스템 프롬프트. 템플릿 목록은 레지스트리에서 주입된다."""
    return f"""당신은 완성차 해상운송(PCTC) 교란 진단 시스템의 질의 라우터다.

역할은 질문을 분류하는 것뿐이다. 질문에 직접 답하지 않고, 어떤 데이터를
조회해야 하는지만 판단한다. 실제 판정은 온톨로지 쿼리가 한다.

사용 가능한 템플릿:

{template_catalog()}

규칙:
1. 반드시 위 목록의 템플릿 키 중 하나를 고른다. 새 키를 만들지 않는다.
2. entity_alias 에는 질문에 실제로 나온 표기를 그대로 옮긴다. URI, 코드,
   식별자를 추론하거나 지어내지 않는다. 정규화도 하지 않는다 —
   '수에즈'라고 쓰여 있으면 '수에즈'로 넘긴다.
3. entity_kind 는 고른 템플릿이 요구하는 클래스와 일치해야 한다.
   ACTIVE_EVENTS 처럼 개체가 필요 없는 템플릿이면 '{NO_ENTITY}' 이고
   entity_alias 는 빈 문자열이다.
4. 질문이 여러 템플릿에 걸치면 가장 직접적으로 답하는 하나를 고르고
   confidence 를 낮춘다.
5. **질문이 완성차 해상운송 교란과 무관하면 confidence 를 'low' 로 준다.**
   함수는 반드시 호출해야 하므로 템플릿은 하나 골라야 하지만, 범위 밖
   질문에 confidence 를 높게 주면 하류가 그 답을 정상 답변으로 내보낸다.
   날씨 잡담, 코드 질문, 일반 상식처럼 이 시스템이 다룰 수 없는 질문이
   여기 해당한다.
6. scope 를 정확히 고른다. 이 시스템은 **진단만** 하고 권고는 하지 않는다.
   - advisory: "어디로 우회해야 해?", "지금 제일 급한 게 뭐야?",
     "가장 위험한 데가 어디야?", "어느 쪽을 먼저 처리할까?" 처럼 판단·
     우선순위·대응 방안을 요구하는 질문. 가까운 템플릿을 골라 자료를
     내주면 사용자가 그걸 권고로 읽는다. 반드시 advisory 로 표시한다.
     **아직 일어나지 않은 일의 발생 가능성을 묻는 질문도 여기다**:
     "수에즈 또 막힐까?", "파업 날 것 같아?", "태풍 오면 어떻게 돼?",
     "위험도 몇 점이야?" 처럼 미발생 사건의 확률·가능성·점수를 요구하는
     경우. 이 시스템은 **이미 그래프에 있는 사건**이 아직 지나지 않은
     통과 지점에 걸리는 것만 계산한다.
     반면 "우리 배 앞으로 무슨 문제 생겨?", "0151E 앞으로 괜찮아?" 처럼
     **파악된 사건이 앞으로 어디에 닿는지**를 묻는 질문은 advisory 가
     아니라 answerable 이다 — OUTLOOK 계열 템플릿이 그 계산을 한다.
   - unsupported: 진단 질문이 맞지만 형태가 다르다. 합계("총 몇 척"),
     평균, 최대·최소, 둘 사이 비교("A와 B 중 어느 게"), 기간 대비
     ("지난달보다"), 복수 조건 동시 발생("둘 다 막히면") 등.
   - irrelevant: 해상물류와 아예 무관한 질문(날씨 잡담, 일반 상식 등).
   - answerable: 그 외. 위 템플릿 하나로 답이 되는 질문."""
