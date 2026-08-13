"""
LLM 출력 스키마 (Pydantic)

여기 있는 모델은 '무엇을 물었는가'까지만 담는다. 답이나 판정은 담지 않는다.
`template` 과 `entity_alias` 는 둘 다 감지 결과이고, 실제 판정은
템플릿 SPARQL 이 한다.

`NO_ENTITY` 를 None 이 아니라 문자열 상수로 둔 이유: 함수 호출 스키마에서
nullable 을 표현하면 enum 과 조합할 때 지저분해지고(특히 Gemini 의 OpenAPI
부분집합에서는 표현 자체가 제한적이다), 무엇보다 '개체를 못 뽑았다'와
'개체가 필요 없다'가 같은 null 로 뭉개진다. 후자는 정상 경로다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

NO_ENTITY = "none"

Confidence = Literal["high", "medium", "low"]

# 질문을 답할 수 있는 형태인가. confidence 와 별개의 축이다 —
# confidence 는 '템플릿을 맞게 골랐나'이고, scope 는 '애초에 고를 게 있나'다.
# 둘을 하나로 뭉치면 '자신 있게 고른 엉뚱한 답'을 걸러낼 수 없다.
#
#   answerable  : 템플릿 하나로 답이 되는 질문
#   advisory    : 판단·우선순위·대응 방안을 요구 -> 서비스 경계상 영구히 안 함
#   unsupported : 진단 질문이지만 합계·비교·기간대비 등 템플릿에 없는 형태
#                 -> 다음 템플릿 후보. 로그로 쌓아 확장 근거로 쓴다.
#   irrelevant  : 해상물류와 무관 -> 로그에 남기지 않는다
#
# 셋으로 나누는 이유는 처방이 다르기 때문이다. advisory 는 만들지 않기로
# 정한 것, unsupported 는 아직 안 만든 것, irrelevant 는 만들 일이 없는 것.
# unsupported 만 로그에 쌓는다 — '오늘 점심 뭐 먹지'가 템플릿 후보 목록에
# 섞이면 그 목록을 빈도순으로 읽을 수 없게 된다.
SCOPES = ("answerable", "advisory", "unsupported", "irrelevant")
Scope = Literal["answerable", "advisory", "unsupported", "irrelevant"]


class RouteDecision(BaseModel):
    """질문 -> (템플릿, 개체 표기) 라우팅 결정."""

    template: str = Field(description="templates.registry.TEMPLATES 의 키")
    entity_alias: str = Field(
        default="",
        description="질문에 나온 개체 표기 그대로. URI 가 아니다.")
    entity_kind: str = Field(
        default=NO_ENTITY,
        description=f"개체의 기대 클래스명. 개체가 필요 없으면 '{NO_ENTITY}'")
    evidence_span: str = Field(
        default="",
        description="이 판단의 근거가 된 질문 내 구절")
    confidence: Confidence = "medium"
    # 키워드 폴백은 이걸 판정할 수 없다(정규식으로 '권고 요구'를 알아볼 수
    # 없다). 그래서 기본값이 answerable 이고, 폴백 경로에서는 이 방어선이
    # 없다는 사실이 그대로 드러난다 — 조용히 막는 척하지 않는다.
    scope: Scope = "answerable"
    # llm | keyword. 라우팅 품질을 사후에 분리 집계하기 위한 표식이며,
    # 모델 출력이 아니라 호출부가 채운다.
    source: str = "llm"
    # 폴백으로 내려온 이유. LLM 실패는 조용히 삼켜도 답은 나오지만, 그러면
    # "설정이 잘못돼 계속 폴백 중"과 "원래 폴백 모드"가 같은 화면이 된다.
    # 실제로 이 필드가 없던 동안 만료된 모델명 때문에 전 질문이 폴백으로
    # 떨어졌는데도 요약은 10/10 을 찍었다.
    fallback_reason: str = ""

    @field_validator("template")
    @classmethod
    def _known_template(cls, v: str) -> str:
        from templates.registry import TEMPLATES
        if v not in TEMPLATES:
            raise ValueError(
                f"알 수 없는 템플릿 '{v}' (허용: {sorted(TEMPLATES)})")
        return v

    @property
    def needs_entity(self) -> bool:
        return self.entity_kind != NO_ENTITY and bool(self.entity_alias)


class ExtractionResult(BaseModel):
    """
    기사 -> 구조화 사건 (ROADMAP 1.3).

    허용값은 전부 온톨로지에서 런타임에 가져와 검증한다. 목록을 여기 복제하면
    클래스를 추가했는데 검증기는 모르는 상태가 조용히 생긴다.

    필드가 '없음'을 표현하는 방식이 두 가지인 것은 의도적이다.
      - 날짜: 빈 문자열. 기사에 없는 게 정상이고, 하류가 게재 시각으로 대체한다.
      - cluster_hint: 'none' 이라는 명시적 값. '못 골랐다'와 '고를 게 없다'를
        같은 빈 값으로 뭉개면 새 위기 발생을 탐지할 수 없다.
    """

    is_relevant: bool
    observed_type: str = ""
    affected_entity_alias: str = ""
    event_start: str = ""
    event_end_estimate: str = ""
    propagation_type: str = ""
    cluster_hint: str = ""
    certainty_level: str = "inferred"
    evidence_span: str = ""
    source: str = "llm"                 # llm | keyword
    fallback_reason: str = ""

    @field_validator("observed_type")
    @classmethod
    def _known_observed_type(cls, v: str) -> str:
        import build_ontology as bo
        if v and v not in bo.observed_types():
            raise ValueError(
                f"알 수 없는 사건 유형 '{v}' (허용: {bo.observed_types()})")
        return v

    @field_validator("propagation_type")
    @classmethod
    def _known_propagation_type(cls, v: str) -> str:
        import build_ontology as bo
        if v and v not in bo.propagation_types():
            raise ValueError(
                f"알 수 없는 전파 유형 '{v}' (허용: {bo.propagation_types()})")
        return v

    @field_validator("certainty_level")
    @classmethod
    def _known_certainty(cls, v: str) -> str:
        import build_ontology as bo
        if v and v not in bo.CERTAINTY_LEVELS:
            raise ValueError(
                f"알 수 없는 확신 수준 '{v}' (허용: {bo.CERTAINTY_LEVELS})")
        return v

    @model_validator(mode="after")
    def _relevant_needs_payload(self) -> "ExtractionResult":
        """
        관련 있다고 했으면 사건을 세울 최소 재료가 있어야 한다.

        함수 스키마에서 이 필드들을 required 로 걸지 않은 이유는 무관한
        기사에까지 사건 유형을 억지로 고르게 만들지 않기 위해서다. 대신
        조건부 필수를 여기서 강제한다 — 안 하면 '관련 있음'이라고 해놓고
        속이 빈 결과가 그대로 승격 단계까지 흘러가 조용히 사라진다.

        `affected_entity_alias` 는 **일부러 빼놓았다.** 처음에는 넣었는데
        실측에서 20건 중 4건이 여기 걸렸다: '이란 정세 속 선박 공격 증가'
        처럼 관련은 있지만 어느 지점인지 특정하지 않는 기사들이다. 이걸
        검증 실패로 처리하면 (1) 사유가 '스키마 위반'으로 잘못 기록되고
        (2) 폴백 추출기가 같은 기사를 다시 분석해 다른 답을 내놓는다.
        대상 없음은 스키마 위반이 아니라 승격 불가이므로, 판정은
        `extractor/promote.py` 가 제 이름을 붙여서 한다.
        """
        if not self.is_relevant:
            return self
        missing = [name for name in ("observed_type", "propagation_type")
                   if not getattr(self, name)]
        if missing:
            raise ValueError(
                f"is_relevant=true 인데 {', '.join(missing)} 가 비어 있다")
        return self
