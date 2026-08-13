"""
PCTC 해상교란 진단 — HTTP 서비스

`ask.py` 의 대화형 루프를 HTTP 로 바꾼 얇은 층이다. 여기서 새로 판정하지
않는다 — 라우팅은 `router/dispatch.py`, 조회는 `templates/registry.py`,
서술은 `reporter/answer.py` 가 그대로 한다. 이 파일이 하는 일은 요청을
`dispatch.answer()` 로 넘기고 결과를 직렬화하는 것뿐이다.

이 파일에 조건 분기로 위험도를 매기거나 응답을 골라 담는 코드가 생기면,
판정이 전송 계층으로 샌 것이다(`reporter/answer.py`·`templates/derive.py`
와 같은 금지 구역이다).

## 운영 그래프는 주기적으로 안전하게 교체한다

데모 모드는 시작할 때 고정 그래프를 한 번 만든다. 운영 모드는 GCS에 게시된
검증 그래프의 버전을 일정 주기로 확인하고, 새 파일의 파싱이 성공했을 때만
메모리 그래프를 원자적으로 교체한다. 갱신 실패 시에는 직전 정상 그래프를
계속 사용한다.

사건 적재는 `refresh_news.py` 배치의 일이지 요청 경로의 일이 아니다. 요청
경로에서는 읽기 전용 그래프만 공유하므로 잠금이 필요 없다.
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

import graphstore
import logsink
import paths
import production
import verification
from api import schemas
from llm import client as llm_client
from reporter import answer as answer_renderer
from router import dispatch
from templates import derive as derivers
from templates import registry
from templates.registry import TEMPLATES


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 로그 디렉터리는 미리 만든다. 첫 미매칭이 났을 때 만들어도 되지만,
    # 쓰기 권한이 없는 배포에서는 그 시점에야 500 으로 드러난다.
    for directory in (paths.EVAL_DIR, paths.OUT_DIR):
        directory.mkdir(parents=True, exist_ok=True)

    app.state.graph_cache = graphstore.GraphCache()
    app.state.graph = app.state.graph_cache.get(force=True)
    yield
    app.state.graph = None
    app.state.graph_cache = None


app = FastAPI(
    title="PCTC 해상교란 진단",
    version="0.2",
    summary="완성차 해상운송 네트워크의 교란 영향을 온톨로지 조회로 진단한다.",
    description=(
        "판정은 SPARQL 이 하고 LLM 은 '어느 질문인가'만 분류한다. "
        "답을 모르면 모른다고 하며, 추측으로 채우지 않는다.\n\n"
        "**서비스 경계는 진단까지다.** 대체 항만·우회 같은 대응 권고와 "
        "미발생 사건의 발생 가능성은 답하지 않는다(`scope=advisory`).\n\n"
        "**데이터는 합성이다.** 실제 운항 판단에 쓰지 않는다."
    ),
    lifespan=lifespan,
)


def _graph(request: Request):
    cache = getattr(request.app.state, "graph_cache", None)
    graph = cache.get() if cache is not None else getattr(request.app.state, "graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="그래프가 아직 준비되지 않았다")
    request.app.state.graph = graph
    return graph


def _resolve_model(name: str | None) -> str:
    """
    라우팅 모델을 정한다.

    CLI 의 `--model` 과 달리 임의 문자열을 받지 않는다. 검증되지 않은 모델은
    강제 호출(mode=ANY)을 안 받아 텍스트로 답할 수 있고, 그러면 라우팅이
    조용히 폴백으로 떨어진다 — 그 성적을 LLM 성적으로 오독하게 된다.
    새 모델은 실호출로 확인한 뒤 `KNOWN_MODELS` 에 넣는다.
    """
    if name is None:
        return llm_client.DEFAULT_MODEL
    if name not in llm_client.KNOWN_MODELS:
        raise HTTPException(
            status_code=422,
            detail=f"검증되지 않은 모델 '{name}'. "
                   f"허용: {sorted(llm_client.KNOWN_MODELS)}")
    return name


def _to_response(ans: dispatch.Answer, elapsed_ms: int,
                 graph) -> schemas.AskResponse:
    decision = None
    columns: list[str] = []
    note = ""

    if ans.decision is not None:
        tpl = TEMPLATES[ans.decision.template]
        decision = schemas.DecisionOut(
            template=ans.decision.template,
            template_title=tpl.title,
            scope=ans.decision.scope,
            confidence=ans.decision.confidence,
            source=ans.decision.source,
            entity_alias=ans.decision.entity_alias,
            entity_kind=ans.decision.entity_kind,
            evidence_span=ans.decision.evidence_span,
            fallback_reason=ans.decision.fallback_reason,
        )
        # 조회까지 간 경우에만 컬럼·각주를 싣는다. 범위 밖으로 막힌 답에
        # 템플릿 각주를 붙이면 '가까운 템플릿'이 답인 것처럼 보인다.
        if ans.ok:
            columns = tpl.output_columns
            note = answer_renderer.note_text(tpl.note) if tpl.note else ""

    failure = None
    if ans.failure is not None:
        failure = schemas.FailureOut(kind=ans.failure.kind,
                                     detail=ans.failure.detail)

    return schemas.AskResponse(
        question=ans.question,
        ok=ans.ok,
        decision=decision,
        entity_uri=ans.entity_uri,
        matched_on=ans.matched_on,
        columns=columns,
        rows=ans.rows,
        evidence=[schemas.EvidenceOut(**item) for item in verification.evidence_for_answer(
            graph, ans.entity_uri, ans.rows)],
        row_count=len(ans.rows),
        note=note,
        failure=failure,
        markdown=answer_renderer.render_answer(ans),
        elapsed_ms=elapsed_ms,
    )


@app.get("/health", response_model=schemas.HealthResponse, tags=["운영"])
def health(request: Request) -> schemas.HealthResponse:
    """
    준비 상태와 라우팅 경로.

    `llm_available` 을 함께 내는 이유: 자격증명이 없어도 서비스는 정상
    응답한다(키워드 폴백). 그래서 '되는데 품질이 낮은' 상태를 헬스체크가
    구분해 주지 않으면 아무도 눈치채지 못한다.
    """
    graph = _graph(request)
    cache = request.app.state.graph_cache
    return schemas.HealthResponse(
        status="ok",
        triples=len(graph),
        templates=len(TEMPLATES),
        as_of=derivers.as_of().isoformat(),
        llm_available=llm_client.available(),
        routing_backend=llm_client.describe_backend(),
        default_model=llm_client.DEFAULT_MODEL,
        known_models=sorted(llm_client.KNOWN_MODELS),
        log_sink=logsink.describe(),
        data_mode=cache.mode,
        graph_source=(graphstore.describe()
                      if cache.mode == "production" else "demo-fixtures"),
        graph_version=cache.graph_version,
        graph_refresh_error=cache.last_error,
        event_data="verified-news" if cache.mode == "production" else "synthetic",
        operation_data="synthetic",
        synthetic_data=True,
    )


@app.get("/templates", response_model=list[schemas.TemplateOut], tags=["조회"])
def templates() -> list[schemas.TemplateOut]:
    """
    답할 수 있는 질문 유형.

    CLI 의 `/help` 와 같은 원천(`TemplateDef.when`)에서 나온다. 예시 문장을
    여기 따로 적으면 템플릿이 늘 때 안내만 낡는다.
    """
    return [
        schemas.TemplateOut(
            key=key,
            title=tpl.title,
            when=tpl.when,
            params=tpl.params,
            output_columns=tpl.output_columns,
            note=answer_renderer.note_text(tpl.note) if tpl.note else "",
        )
        for key, tpl in sorted(TEMPLATES.items())
    ]


@app.get("/events", tags=["조회"])
def events(request: Request) -> list[dict[str, str | None]]:
    """지금 그래프에 있는 사건. 무엇을 물어볼 수 있는지의 실제 목록이다."""
    return verification.active_events(
        _graph(request), require_verified=production.data_mode() == "production")


@app.post("/ask", response_model=schemas.AskResponse, tags=["진단"])
def post_ask(request: Request, body: schemas.AskRequest) -> schemas.AskResponse:
    """
    질문 하나를 진단한다.

    실패해도 200 으로 돌려준다. 라우팅 실패·매핑 실패·범위 밖 판정은 이
    시스템의 **정상 동작**이고 각각 이름이 붙어 있다(`failure.kind`).
    HTTP 오류로 바꾸면 '서버가 고장났다'와 '답할 수 없는 질문이다'가
    한 덩어리가 되어, 커버리지 로그가 가리키는 확장 대상을 읽을 수 없게 된다.
    """
    model = _resolve_model(body.model)
    started = time.perf_counter()
    graph = _graph(request)
    ans = dispatch.answer(graph, body.question,
                          use_llm=body.use_llm, model=model)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return _to_response(ans, elapsed_ms, graph)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    """
    예상하지 못한 실패는 조용히 넘기지 않는다.

    대화형 루프가 예외를 잡아 보여주고 세션을 유지하는 것과 같은 취지다.
    여기서 빈 결과를 돌려주면 사용자는 '영향 없음'으로 읽는다.
    """
    return JSONResponse(
        status_code=500,
        content={"error": type(exc).__name__, "detail": str(exc)},
    )


def main() -> None:
    """`python -m api.main` 으로도 띄울 수 있게 한다."""
    import uvicorn

    uvicorn.run(
        "api.main:app",
        host=os.environ.get("PCTC_HOST", "127.0.0.1"),
        port=int(os.environ.get("PCTC_PORT", "8000")),
        reload=os.environ.get("PCTC_RELOAD", "").lower() in ("1", "true"),
    )


if __name__ == "__main__":
    main()
