"""
Gemini 호출 (function calling 으로 스키마 강제)

프레임워크가 아니다. 요청 1회 = 라우팅 결정 1개. 루프도 에이전트도 없다.

접속은 **Vertex AI 하나뿐**이다. API 키(AI Studio) 경로는 두지 않는다.

    GOOGLE_CLOUD_PROJECT + GOOGLE_CLOUD_LOCATION + ADC

API 키 경로를 남기지 않는 이유: 두 접속 방식은 **쓸 수 있는 모델이 다르고
오류 의미도 다르다**(아래 KNOWN_MODELS 주석 참조). 폴백으로 남겨 두면
어느 쪽으로 나갔는지에 따라 결과가 달라지는데, 그 차이는 지표에 드러나지
않는다. 경로가 하나면 실패는 항상 같은 곳에서 같은 이유로 난다.

인증은 키가 아니라 ADC(Application Default Credentials)다.
`gcloud auth application-default login` 을 한 번 실행해 두어야 한다 —
이건 코드가 대신 해줄 수 없고, 안 돼 있으면 호출 시점에 드러난다.

파라미터 선택 근거
  - `mode="ANY"` + `allowed_function_names` 로 함수 호출을 강제한다.
    자유 텍스트가 나올 자리를 없애야 "스키마 강제"라는 말이 성립한다.
  - `temperature=0`. 라우팅은 열거된 선택지 중 하나를 고르는 분류 문제라
    표본 다양성이 정확도를 떨어뜨리기만 한다.
  - `thinking_budget=0`. 같은 이유로 추론 깊이가 정확도를 올리지 않는다.
    이 설정을 지원하지 않는 모델도 있어 실패해도 넘어간다(아래 주석 참조).

호출 간 간격 조절(RPM 대응)은 하지 않는다. 429 는 `LLMRateLimited` 로
분류해서 올려보내고, 판단은 호출부에 맡긴다.
"""

from __future__ import annotations

import config
from llm import extraction
from llm.models import ExtractionResult, RouteDecision
from llm.skills import TOOL_NAME, build_system_prompt, to_gemini_declaration

# 갈아끼워볼 만한 후보. **Vertex(us-central1) 에서 실제 호출로 확인한 것만**
# 적는다. 여기 있는 이름이 다른 접속 방식에서도 되리라 가정하면 안 된다 —
# 측정(2026-08-12): Vertex 는 2.5 계열이 되고 3.x 가 404
# "Publisher model not found", 같은 날 AI Studio 키는 정확히 반대였다.
# 그 엇갈림이 API 키 경로를 아예 두지 않는 이유 중 하나다.
#
# 후보를 늘릴 때는 목록 조회가 아니라 실제 호출로 검증한다.
# `list_models()` 에 뜬다고 호출되는 게 아니다.
KNOWN_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
)

DEFAULT_MODEL = KNOWN_MODELS[0]

# 설정 환경변수. 값은 셸 또는 저장소 루트 `.env`(config.py)에서 온다.
VERTEX_PROJECT_ENV = "GOOGLE_CLOUD_PROJECT"
VERTEX_LOCATION_ENV = "GOOGLE_CLOUD_LOCATION"
DEFAULT_LOCATION = "us-central1"

# 모델별 기능 지원 여부를 프로세스 내에서 1회만 탐지한다. 질문마다 같은
# 400 을 맞고 재시도하면 요청 수가 두 배가 된다.
_CAPABILITIES: dict[str, dict[str, bool]] = {}


def capabilities(model: str) -> dict[str, bool]:
    """탐지 결과. 낙관적으로 시작해 400 을 맞으면 끈다."""
    return _CAPABILITIES.setdefault(
        model, {"forced_call": True, "thinking_budget": True})


class LLMUnavailable(RuntimeError):
    """프로젝트 미설정, ADC 미로그인, 패키지 미설치, 호출 실패 등."""


class LLMProtocolError(RuntimeError):
    """호출은 됐는데 기대한 function call 응답이 아니다."""


class LLMRateLimited(LLMUnavailable):
    """
    429. 재시도로 풀릴 수도, 안 풀릴 수도 있다.

    같은 코드가 두 가지를 뜻한다: 할당량 초과(기다리면 풀린다)와
    결제 문제(`credits are depleted` 류 — 결제 전까지 안 풀린다).
    본문을 보지 않고 재시도하면 후자에서 무한히 헛돈다.
    """


def vertex_project() -> str | None:
    """빈 문자열은 미설정으로 본다 — `.env` 의 `KEY=` 는 설정이 아니다."""
    return config.env(VERTEX_PROJECT_ENV)


def vertex_location() -> str:
    return config.env(VERTEX_LOCATION_ENV, DEFAULT_LOCATION)


def describe_backend() -> str:
    """진단 메시지용 한 줄. 자격증명 값 자체는 절대 싣지 않는다."""
    project = vertex_project()
    if not project:
        return (f"{VERTEX_PROJECT_ENV} 가 없다 — {config.ENV_FILE} 에 "
                f"프로젝트 ID 를 설정한다")
    return (f"Vertex AI (project={project}, "
            f"location={vertex_location()}, 인증=ADC)")


def available() -> bool:
    """
    설정과 SDK 가 갖춰져 있는지. 실제 호출은 하지 않는다.

    이 함수가 True 여도 호출은 실패할 수 있다 — ADC 로그인 여부는 여기서
    확인하지 않기 때문이다. 확인하려면 토큰을 받아와야 하고, 그건 '실제
    호출은 하지 않는다'는 이 함수의 계약을 깬다. ADC 미로그인은 호출 시점에
    `LLMUnavailable` 로 드러나며, 메시지에 조치 방법이 붙는다.
    """
    if not vertex_project():
        return False
    try:
        from google import genai  # noqa: F401
    except ImportError:
        return False
    return True


def _make_client():
    try:
        from google import genai
    except ImportError as e:
        raise LLMUnavailable(
            "google-genai 패키지가 없다: pip install google-genai") from e

    project = vertex_project()
    if not project:
        raise LLMUnavailable(describe_backend())

    try:
        return genai.Client(vertexai=True, project=project,
                            location=vertex_location())
    except Exception as e:
        # ADC 미설정이 여기서 터진다. 원문 예외만 올리면 사용자는
        # 'DefaultCredentialsError' 를 보고 무엇을 해야 하는지 모른다.
        raise LLMUnavailable(
            f"Vertex 클라이언트를 만들 수 없다 ({type(e).__name__}: {e}). "
            f"터미널에서 `gcloud auth application-default login` 을 "
            f"먼저 실행한다") from e


def list_models(client=None) -> list[str]:
    """
    generateContent 가 가능한 모델 목록.

    Vertex 에서는 이 목록이 비거나 실패할 수 있다. `models.list()` 가
    프로젝트에 등록된 모델(튜닝된 것 등)을 돌려주지, 퍼블리셔 모델
    카탈로그를 돌려주지는 않기 때문이다. 목록이 비어도 호출은 된다.
    **목록은 호출 가능 여부의 근거가 아니다** — 목록에 뜨는데 404 가 나는
    경우를 실제로 겪었다. 후보 모델은 반드시 호출로 검증한다.
    """
    client = client or _make_client()
    out = []
    try:
        for m in client.models.list():
            actions = getattr(m, "supported_actions", None) or []
            if not actions or "generateContent" in actions:
                out.append((m.name or "").removeprefix("models/")
                           .removeprefix("publishers/google/models/"))
    except Exception as e:
        raise LLMUnavailable(f"모델 목록 조회 실패 ({describe_backend()}): {e}") from e
    return sorted(n for n in out if n)


def call_function(contents: str, *, system_instruction: str,
                  declaration: dict, tool_name: str,
                  model: str = DEFAULT_MODEL, client=None) -> dict:
    """
    함수 호출 1회. 모델이 채운 인자 dict 를 그대로 돌려준다.

    라우팅과 추출이 공유한다. 스킬마다 이 루프를 복제하면 옵션 저하 탐지
    (아래 참조)가 스킬별로 따로 학습되어, 같은 모델에 같은 400 을 두 번씩
    맞는다. 스킬이 다르다고 모델의 지원 범위가 달라지지는 않는다.
    """
    from google.genai import errors as genai_errors
    from google.genai import types

    client = client or _make_client()
    caps = capabilities(model)

    def build_config() -> dict:
        """현재까지 탐지된 지원 범위로 config 를 조립한다."""
        cfg = dict(
            system_instruction=system_instruction,
            temperature=0,
            tools=[types.Tool(function_declarations=[declaration])],
        )
        if caps["forced_call"]:
            # 이게 있어야 "스키마 강제"가 성립한다. Gemma 계열은 지원이
            # 문서화돼 있지 않아 400 이 날 수 있고, 그러면 모델이 함수 대신
            # 텍스트로 답할 여지가 생긴다 — 정확도 저하로 나타나며,
            # 잘못된 판정으로는 이어지지 않는다(하류 검증이 남아 있다).
            cfg["tool_config"] = types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode="ANY", allowed_function_names=[tool_name]))
        if caps["thinking_budget"]:
            cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        return cfg

    # 400 을 맞으면 지원되지 않는 옵션을 하나씩 끄고 재시도한다. 끈 사실은
    # 모델 단위로 기억하므로 같은 프로세스에서 같은 400 을 반복하지 않는다.
    # 순서가 중요하다: thinking_budget 은 정확도와 무관한 비용 최적화라
    # 먼저 버리고, forced_call 은 마지막까지 지킨다.
    for drop in (None, "thinking_budget", "forced_call"):
        if drop is not None:
            if not caps[drop]:
                continue
            caps[drop] = False
        try:
            response = client.models.generate_content(
                model=model, contents=contents,
                config=types.GenerateContentConfig(**build_config()))
            break
        except genai_errors.ClientError as e:
            code = getattr(e, "code", None)
            if code == 429:
                depleted = "credits are depleted" in str(e)
                kind = "크레딧 소진(결제 필요)" if depleted else "요청 한도 초과"
                raise LLMRateLimited(f"{kind}: {e}") from e
            if code != 400 or drop == "forced_call":
                raise LLMUnavailable(f"Gemini 호출 실패: {e}") from e
        except genai_errors.APIError as e:
            raise LLMUnavailable(f"Gemini 호출 실패: {e}") from e
    else:
        raise LLMUnavailable(f"{model} 이 함수 호출 요청을 받아들이지 않는다")

    calls = response.function_calls or []
    for fc in calls:
        if fc.name == tool_name:
            return dict(fc.args)

    raise LLMProtocolError(
        f"function call 이 없다 (후보 {[c.name for c in calls]}). "
        f"본문: {(response.text or '')[:200]!r}")


def route(question: str, *, model: str = DEFAULT_MODEL,
          client=None) -> RouteDecision:
    """질문 하나를 라우팅 결정으로 바꾼다."""
    args = call_function(
        question,
        system_instruction=build_system_prompt(),
        declaration=to_gemini_declaration(),
        tool_name=TOOL_NAME,
        model=model, client=client)
    return RouteDecision(**args, source="llm")


def extract(article_text: str, graph, *, model: str = DEFAULT_MODEL,
            client=None) -> ExtractionResult:
    """
    기사 하나를 구조화 사건으로 추출한다(ROADMAP 1.3).

    `graph` 를 받는 이유: cluster_hint 의 enum 이 지금 열려 있는 위기
    클러스터에 달려 있어 스키마만으로는 정해지지 않는다.
    """
    args = call_function(
        article_text,
        system_instruction=extraction.build_system_prompt(graph),
        declaration=extraction.to_gemini_declaration(graph),
        tool_name=extraction.TOOL_NAME,
        model=model, client=client)
    return ExtractionResult(**args, source="llm")
