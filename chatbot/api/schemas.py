"""
API 요청·응답 스키마

설계 기준 하나: **CLI 가 보여주는 것을 JSON 도 전부 보여준다.**

마크다운만 돌려주면 프로그램으로 소비하는 쪽이 표만 파싱해 쓰게 되는데,
이 시스템에서 가장 위험한 실패는 '엉뚱한 질문에 대한 맞는 답'이라
경고가 붙어 있느냐가 표의 내용만큼 중요하다. 그래서 `confidence`,
`scope`, `failure.kind`, `fallback_reason` 을 별도 필드로 올린다.
사람이 읽을 마크다운은 `markdown` 에 그대로 실어 두 경로가 갈라지지 않게 한다.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000,
                          description="자연어 질문")
    use_llm: bool = Field(
        default=True,
        description="False 면 키워드 폴백만 쓴다. 폴백은 scope 를 판정하지 "
                    "못하므로 범위 밖 질문 방어선이 없다.")
    model: str | None = Field(
        default=None,
        description="라우팅 모델. 미지정이면 서버 기본값. "
                    "실호출로 검증된 후보만 허용한다.")


class DecisionOut(BaseModel):
    """라우팅 결정. 답을 검토하려면 이게 있어야 한다."""

    template: str
    template_title: str
    scope: str
    confidence: str
    source: str = Field(description="llm | keyword")
    entity_alias: str = ""
    entity_kind: str = ""
    evidence_span: str = ""
    fallback_reason: str = Field(
        default="",
        description="폴백으로 내려온 이유. 비어 있지 않다면 이 답의 라우팅은 "
                    "LLM 이 아니라 키워드 규칙이 골랐다는 뜻이다.")


class FailureOut(BaseModel):
    """
    실패에는 항상 이름이 붙는다.

    kind: routing | advisory | unsupported | irrelevant | entity_missing
          | unmatched | rejected

    '모르겠다'와 '조회했더니 0건'을 같은 얼굴로 내보내면 사용자는 없는
    안전을 믿게 된다. 0건은 실패가 아니라 `ok=true, row_count=0` 이다.
    """

    kind: str
    detail: str


class EvidenceOut(BaseModel):
    """답변 판단에 연결된 실제 기사 근거."""

    headline: str
    sourceName: str
    sourceTier: str
    publishedAt: str
    articleUrl: str | None = None
    evidenceQuote: str | None = None


class AskResponse(BaseModel):
    question: str
    ok: bool = Field(description="실패 없이 조회까지 갔는가. 0건도 true 다.")
    decision: DecisionOut | None = None
    entity_uri: str | None = None
    matched_on: str | None = Field(
        default=None, description="질문 표기가 실제로 매칭된 그래프상 표기")
    columns: list[str] = []
    rows: list[dict[str, str | None]] = []
    evidence: list[EvidenceOut] = Field(
        default_factory=list,
        description="답변에 연결된 기사 출처. 원문 URL과 사건 근거 발췌 포함")
    row_count: int = 0
    note: str = Field(
        default="",
        description="템플릿이 선언한 계산의 전제. 0건일 때도 함께 온다 — "
                    "0건을 '안전'으로 읽는 것을 막는 문장이다.")
    failure: FailureOut | None = None
    markdown: str = Field(description="CLI 와 동일한 렌더 결과")
    elapsed_ms: int = 0


class TemplateOut(BaseModel):
    key: str
    title: str
    when: str = Field(description="이 템플릿을 언제 고르는가. 라우터 프롬프트와 "
                                  "도움말이 공유하는 원천 문장이다.")
    params: dict[str, str] = Field(description="파라미터명 -> 기대 클래스")
    output_columns: list[str] = []
    note: str = ""


class HealthResponse(BaseModel):
    status: str
    triples: int
    templates: int
    as_of: str = Field(description="향후 전망의 기준 시각 (PCTC_AS_OF)")
    llm_available: bool
    routing_backend: str
    default_model: str
    known_models: list[str]
    log_sink: str = Field(
        description="커버리지 로그가 실제로 쌓이는 곳. 컨테이너 로컬 경로면 "
                    "인스턴스가 죽을 때 함께 사라진다는 뜻이다.")
    data_mode: str = Field(description="demo | production")
    graph_source: str
    graph_version: str
    graph_refresh_error: str = ""
    event_data: str = Field(description="synthetic | verified-news")
    operation_data: str = Field(description="현재는 synthetic")
    synthetic_data: bool = Field(
        default=True,
        description="운항·화물까지 모두 실데이터인지 여부. 현재는 항상 true다.")
