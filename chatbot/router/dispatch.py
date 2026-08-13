"""
질의응답 dispatch

    질문 -> [라우팅] -> [alias->URI 매핑] -> [화이트리스트 검증] -> 템플릿 실행 -> 서술

고정된 DAG 이다. LLM 이 다음 행동을 고르는 자리는 없다 — 첫 단계에서 어느
템플릿인지 한 번 말하고 끝이며, 그 출력조차 registry 의 키 enum 과
`validate_param` 의 ASK 쿼리를 통과해야 실행에 닿는다.

실패는 전부 이름이 붙는다(`Answer.failure`). '모르겠다'와 '조회했더니 0건'을
같은 얼굴로 내보내면 커버리지 지표가 오염되고, 사용자는 없는 안전을
믿게 된다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from rdflib import Graph

import paths
from llm import client as llm_client
from llm.models import RouteDecision
from mapper import resolve as mapper
from templates import registry


UNSUPPORTED_LOG = paths.EVAL_DIR / "unsupported_questions.jsonl"


class RouteFailure(NamedTuple):
    # routing | advisory | unsupported | entity_missing | unmatched | rejected
    kind: str
    detail: str


def log_unsupported(question: str, decision: RouteDecision,
                    path: Path = UNSUPPORTED_LOG) -> None:
    """
    템플릿으로 계산할 수 없는 질문을 쌓는다.

    미매칭 로그가 '온톨로지에 없는 개체' 목록이라면, 이건 '없는 템플릿'
    목록이다. 다음에 무엇을 만들지를 감이 아니라 빈도로 정하기 위한 것이며,
    자유 SPARQL 생성(ROADMAP 7번)이 정말 필요한지도 이 로그가 답한다 —
    유형이 몇 개로 수렴하면 템플릿 몇 개를 더 만드는 편이 낫다.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "question": question,
        "nearest_template": decision.template,
        "evidence_span": decision.evidence_span,
        "source": decision.source,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


@dataclass
class Answer:
    question: str
    decision: RouteDecision | None = None
    entity_uri: str | None = None
    matched_on: str | None = None
    rows: list[dict] = field(default_factory=list)
    failure: RouteFailure | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None

    @property
    def template_title(self) -> str:
        if self.decision is None:
            return "-"
        return registry.TEMPLATES[self.decision.template].title


def decide(g: Graph, question: str, *, use_llm: bool = True,
           model: str = llm_client.DEFAULT_MODEL) -> RouteDecision:
    """
    라우팅 결정 하나를 얻는다.

    LLM 을 쓸 수 없으면 키워드 폴백으로 내려간다. 폴백 결과는
    `source="keyword"` 로 표시되므로 사후 집계에서 섞이지 않는다.

    폴백은 설계된 동작이지만 **조용해서는 안 된다.** 이유를
    `fallback_reason` 에 실어 올린다. 설정 오류(만료된 모델명, 결제 중단)는
    질문마다 똑같이 재현되므로, 이유를 버리면 사용자는 폴백 정확도를
    LLM 정확도로 착각한 채 계속 쓰게 된다.
    """
    from router import keyword

    reason = ""
    if use_llm:
        if not llm_client.available():
            reason = "자격증명 또는 SDK 없음"
        else:
            try:
                return llm_client.route(question, model=model)
            except (llm_client.LLMUnavailable,
                    llm_client.LLMProtocolError) as e:
                reason = f"{type(e).__name__}: {e}"

    decision = keyword.route(g, question)
    decision.fallback_reason = reason
    return decision


def answer(g: Graph, question: str, *, use_llm: bool = True,
           model: str = llm_client.DEFAULT_MODEL,
           log_misses: bool = True) -> Answer:
    """질문 하나를 끝까지 처리한다."""
    result = Answer(question=question)

    try:
        decision = decide(g, question, use_llm=use_llm, model=model)
    except Exception as e:                      # 스키마 위반 포함
        result.failure = RouteFailure("routing", f"라우팅 실패: {e}")
        return result
    result.decision = decision

    # 답할 수 있는 형태가 아니면 조회하지 않는다. 가까운 템플릿의 자료를
    # 내주면 사용자가 그걸 질문에 대한 답으로 읽는다 — 특히 advisory 는
    # 항로 목록이 우회 제안으로 읽히는 자리라, 권고를 만들지 않는다는
    # 원칙이 로직이 아니라 출력에서 무너진다.
    if decision.scope == "advisory":
        result.failure = RouteFailure(
            "advisory",
            "판단·우선순위·대응 방안, 또는 아직 일어나지 않은 일의 발생 "
            "가능성을 묻는 질문이다. 이 시스템은 **이미 확인된 사건이 우리 "
            "자산에 닿는 경로**까지만 계산한다 — 무엇이 얼마나 영향받는지는 "
            "답하지만, 무엇을 해야 하는지와 앞으로 무슨 일이 터질지는 "
            "답하지 않는다")
        return result
    if decision.scope == "unsupported":
        if log_misses:
            log_unsupported(question, decision)
        result.failure = RouteFailure(
            "unsupported",
            "진단 질문이 맞지만 지금 템플릿으로 계산할 수 없는 형태다 "
            "(합계·비교·기간 대비 등). 확장 대상으로 기록했다")
        return result
    if decision.scope == "irrelevant":
        # 로그에 남기지 않는다. 이 로그는 템플릿 후보 목록이고, 무관한
        # 질문이 섞이면 빈도로 우선순위를 정할 수 없게 된다.
        result.failure = RouteFailure(
            "irrelevant",
            "완성차 해상운송 교란과 무관한 질문이다. 다루는 범위는 "
            "`/help` 로 확인할 수 있다")
        return result

    tpl = registry.TEMPLATES[decision.template]
    params: dict[str, str] = {}

    if tpl.params:
        param_name, expected_class = next(iter(tpl.params.items()))

        if not decision.needs_entity:
            # 라우터가 표기를 아예 못 뽑은 경우도 커버리지 로그에 남긴다.
            # 여기서 조용히 반환하면 '매핑 실패'만 로그에 쌓이고 '표기 추출
            # 실패'는 통계에서 사라져, 미커버 개체 규모가 실제보다 작아 보인다.
            if log_misses:
                mapper.log_unmatched(
                    mapper.ResolveResult(
                        alias=decision.entity_alias,
                        expected_class=expected_class,
                        reason="라우터가 질문에서 표기를 뽑지 못함"),
                    question)
            result.failure = RouteFailure(
                "entity_missing",
                f"'{tpl.title}' 는 개체가 필요한데 질문에서 표기를 뽑지 못했다")
            return result

        if decision.entity_kind != expected_class:
            # 분류는 맞췄는데 개체 종류를 잘못 말한 경우. 템플릿 선언을
            # 정답으로 삼고 진행하되, 그대로 기록은 남는다.
            expected_class = tpl.params[param_name]

        found = mapper.resolve(g, decision.entity_alias, expected_class)
        if not found.ok:
            if log_misses:
                mapper.log_unmatched(found, question)
            result.failure = RouteFailure(
                "unmatched",
                f"'{decision.entity_alias}' 를 pctc:{expected_class} 로 "
                f"매핑하지 못했다 ({found.reason})")
            return result

        result.entity_uri = found.uri
        result.matched_on = found.matched_on
        params[param_name] = found.uri

    try:
        result.rows = registry.run(g, decision.template, **params)
    except registry.ParameterError as e:
        result.failure = RouteFailure("rejected", f"파라미터 검증 거부: {e}")
    return result
