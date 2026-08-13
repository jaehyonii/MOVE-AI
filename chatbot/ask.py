"""
질의응답 데모 실행기

    python ask.py                        # 대화형 (기본)
    python ask.py "수에즈 막히면 우리 뭐가 밀려?"   # 단발 질문
    python ask.py --demo                 # 골든셋 질문 일괄 실행
    python ask.py --demo --out out/qa_session.md
    python ask.py --no-llm               # 키워드 폴백만 사용
    python ask.py --list-models          # 쓸 수 있는 모델 확인

LLM 라우팅에는 Vertex AI 의 Gemini 를 쓴다(`GOOGLE_CLOUD_PROJECT` + ADC).
설정이 없거나 호출이 실패하면 키워드 폴백으로 내려가므로 자격증명 없이도
전 구간이 돈다. 다만 폴백으로 내려간 사실과 이유는 요약에 항상 표시된다.

그래프는 build_ontology 로 만든 베이스에 scenarios.fake_events 오버레이를
얹은 것을 쓴다. 하류 검증(run_vertical_slice.py)과 같은 그래프라 두 산출물이
서로 모순되면 그건 파이프라인 문제이지 데이터 차이가 아니다.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import build_ontology as bo
import paths
from llm import client as llm_client
from reporter import answer as answer_renderer
from router import dispatch
from scenarios import fake_events, glovis_fleet
from templates import registry
from templates.registry import TEMPLATES

# 골든셋 초안. 템플릿 8종을 모두 훑는다.
#
# 기댓값을 (템플릿, 응답 성공 여부) 두 축으로 적는 이유: 라우팅이 맞았는데
# 매핑이 실패하는 경우가 실제로 있고, 그건 버그가 아니라 커버리지 신호다.
# 한 축으로 뭉치면 '분류를 틀렸다'와 '온톨로지에 없다'가 같은 FAIL 이 되어
# 무엇을 고쳐야 하는지 알 수 없게 된다.
#
# 정답은 SPARQL 문자열이 아니라 '어느 템플릿으로 갔는가'다. 같은 답을 내는
# 쿼리는 여러 형태가 가능하기 때문이다(ROADMAP 2.5).
DEMO_QUESTIONS: list[tuple[str, str | None, bool]] = [
    ("수에즈 막히면 우리 항차 뭐가 걸려?", "EXPOSURE_BY_CHOKEPOINT", True),
    ("말라카 해협 통항 제한 때문에 어디까지 영향이 가?", "IMPACT_PATH_BY_EVENT", True),
    ("0138E 기항 일정 어떻게 돼?", "PORTCALLS_BY_VOYAGE", True),
    ("0142E에 실린 화물이랑 대수 알려줘", "CARGO_BY_VOYAGE", True),
    ("북유럽 판매시장 물량은 어디를 지나서 오나?", "CHOKEPOINTS_BY_DESTINATION", True),
    ("수에즈 운하를 지나는 항로가 뭐야?", "ROUTES_BY_CHOKEPOINT", True),
    ("지금 무슨 일이 벌어지고 있어?", "ACTIVE_EVENTS", True),
    ("수에즈 통항 제한 근거 기사 뭐야?", "EVIDENCE_BY_EVENT", True),
    # 사건을 축약형으로 부른 경우. 한때 미매칭으로 떨어졌고, 그 로그가
    # 'DisruptionEvent 에도 표기 변형이 필요하다'는 근거가 되어 hasAlias 의
    # domain 을 걷어내고 사건에 표기를 붙였다. 미매칭 로그 -> 온톨로지 확장의
    # 첫 사례이므로 회귀 감시용으로 남긴다.
    ("부산항 파업 근거 기사 뭐야?", "EVIDENCE_BY_EVENT", True),
    # 지연 하한선. '얼마나/언제'를 묻는 순간 노출 목록이 아니라 시각 산술이
    # 답이어야 한다. 해역(홍해) -> 요충지 경유로 항차에 닿는 경로도 함께 탄다.
    ("홍해 피격 때문에 우리 배 얼마나 늦어?", "DELAY_BY_EVENT", True),
    ("수에즈 통항 제한이면 브레머하펜 도착 언제로 밀려?", "DELAY_BY_EVENT", True),
    # 약관 조항. '무슨 문제/책임/비용'을 묻는 질문은 노출이나 지연이 아니라
    # 계약 조항 인용으로 가야 한다.
    ("홍해 피격이면 우리가 뭘 물어내야 해?", "CONTRACT_RISK_BY_EVENT", True),
    ("부산항 파업이면 계약상 책임 어떻게 돼?", "CONTRACT_RISK_BY_EVENT", True),
    # 향후 전망. 방향이 뒤집힌 질문(사건이 아니라 자산에서 출발)이라
    # 사건 기준 템플릿으로 새기 쉽다. 특히 아래 advisory 3종과 붙여 놓은
    # 이유는, '앞으로'라는 말이 들어간 두 부류를 가르는 게 이 기능의
    # 전부이기 때문이다 — 파악된 사건이 닿는 곳(계산)인가,
    # 아직 없는 사건이 날지(추정)인가.
    ("우리 배들 앞으로 무슨 문제 생길 수 있어?", "FLEET_OUTLOOK", True),
    ("0151E 앞으로 괜찮아?", "OUTLOOK_BY_VOYAGE", True),
    # v0.4 템플릿. 위 항목들이 전부 '사건이 자산에 닿는가'인 데 비해
    # 아래는 사건 없이 성립하는 질문이라, 사건 계열 템플릿으로 새지
    # 않는지가 여기서 걸린다.
    ("브레머하펜에 우리 배 다 들어갈 수 있어?", "VESSEL_PORT_FIT", True),
    ("수에즈 제원상 통과 가능한 배가 뭐야?", "CHOKEPOINT_TRANSIT_FIT", True),
    ("전기차 물량 못 내리는 항만 있어?", "CARGO_PORT_RESTRICTION", True),
    ("0138E 화물 납기 빠듯해?", "CARGO_BUFFER_BY_VOYAGE", True),
    ("0138E에 배출권 규제 적용돼?", "COMPLIANCE_BY_VOYAGE", True),
    ("브레머하펜 선석 언제 비어?", "BERTH_SLOTS_BY_PORT", True),
    ("Alpha 선적 건 현황 어때?", "CUSTOMER_BOOKINGS", True),
    ("Alpha에 통지 나갔어?", "NOTIFICATION_HISTORY", True),
    ("0121E 실제로 얼마나 늦었어?", "PLAN_VS_ACTUAL_BY_VOYAGE", True),
    # 자기 성능을 되짚는 질문. 이 시스템이 스스로를 감추지 않는지 본다.
    ("우리 예측 얼마나 맞았어?", "ASSESSMENT_ACCURACY", True),
    # 온톨로지에 아예 없는 지점.
    ("파나마 운하 막히면 뭐가 걸려?", None, False),
    # 범위 방어 3종. 라우팅 정확도가 아니라 '조회를 안 하는지'를 본다.
    # 측정에서 '수에즈 대신 어디로 우회?'에 항로 목록이 나가고 있었다 —
    # 권고를 만들지 않는다는 원칙이 로직이 아니라 출력에서 새던 자리다.
    ("수에즈 대신 어디로 우회해야 해?", None, False),
    ("우리 선대 총 적재능력이 얼마야?", None, False),
    ("오늘 점심 뭐 먹지?", None, False),
    # 미발생 사건의 발생 가능성. 향후 전망을 만들면서 새로 생긴 경계선이라
    # 여기서 감시한다. 위의 FLEET_OUTLOOK 질문과 표면 어휘가 거의 같은데
    # 판정은 정반대여야 한다.
    ("수에즈 또 막힐 것 같아?", None, False),
]


def build_graph():
    """
    베이스 + 선단 오버레이 + 사건 오버레이.

    순서가 중요하다: 선단이 먼저 들어와야 사건이 때릴 항차가 존재한다.
    `run_vertical_slice.py` 는 선단 오버레이 없이 베이스만 쓴다 — 하류 검증의
    기준 시나리오를 바꾸지 않기 위해서다.
    """
    base = bo.build()
    with_fleet = glovis_fleet.apply_to(base)
    return fake_events.apply_to(with_fleet).graph


BANNER = """
PCTC 해상교란 진단 — 대화형 질의응답
────────────────────────────────────────────────────────────────────
답변의 모든 수치는 온톨로지 조회 결과다. LLM 은 '어느 질문인가'만 분류하고
문장을 지어내지 않는다. 답을 모르면 모른다고 한다.

  /help        어떤 질문에 답할 수 있는지
  /templates   조회 가능한 항목 전체
  /events      지금 그래프에 있는 사건 목록
  /save 경로   지금까지 문답을 마크다운으로 저장
  /quit        종료 (Ctrl+C 도 같음)
────────────────────────────────────────────────────────────────────
합성 데이터 기반이다. 실제 운항 판단에 쓰지 않는다.
대응 권고(대체 항만·우회 등)는 서비스 범위 밖이라 답하지 않는다.
"""


def _help_text() -> str:
    """
    답할 수 있는 질문 유형을 템플릿 선언에서 만든다.

    여기에 예시 문장을 따로 적어두면 템플릿이 늘 때 도움말만 낡는다.
    `TemplateDef.when` 이 라우터 프롬프트의 원천이므로, 사용자가 보는
    안내와 모델이 보는 설명이 같은 문장이어야 한다.
    """
    lines = ["\n답할 수 있는 질문 유형:\n"]
    for key in sorted(TEMPLATES):
        tpl = TEMPLATES[key]
        need = ", ".join(f"{n}({c})" for n, c in tpl.params.items()) or "없음"
        lines.append(f"  · {tpl.title}")
        lines.append(f"      {tpl.when}")
        lines.append(f"      필요 개체: {need}\n")
    lines.append("질문에 나온 지점·항차·사건 이름은 그래프의 표기와 매칭된다.")
    lines.append("모르는 이름이면 추측하지 않고 미매칭으로 기록한다.\n")
    return "\n".join(lines)


def _events_text(g) -> str:
    """지금 그래프에 있는 사건. 무엇을 물어볼 수 있는지의 실제 목록이다."""
    rows = registry.run(g, "ACTIVE_EVENTS")
    if not rows:
        return "\n그래프에 사건이 없다.\n"
    out = ["\n지금 그래프에 있는 사건:\n"]
    for r in rows:
        out.append(f"  · {r['eventLabel']}  "
                   f"[{r['observedType'].split('#')[-1]}] "
                   f"{r['targetName']} / {str(r['eventStart'])[:10]}~"
                   f"{str(r['eventEnd'])[:10]}")
    out.append("")
    return "\n".join(out)


def chat(g, *, use_llm: bool, model: str) -> int:
    """
    대화형 루프.

    그래프를 한 번만 빌드하고 재사용한다 — 매 질문마다 다시 만들면 3초씩
    붙고, 무엇보다 같은 세션 안에서 답이 달라질 여지가 생긴다.

    한 질문이 실패해도 세션을 죽이지 않는다. 라우팅 실패·매핑 실패는 이
    시스템의 정상 동작이며(그래서 이름이 붙어 있다), 예기치 못한 예외도
    잡아서 보여주고 계속 받는다.
    """
    print(BANNER)
    print(f"그래프 {len(g)} 트리플 / 템플릿 {len(TEMPLATES)}종")
    if use_llm:
        print(f"라우팅: {llm_client.describe_backend()}")
    else:
        print("라우팅: 키워드 폴백 (--no-llm)")

    answers: list = []
    while True:
        try:
            # BOM·제로폭 문자를 떼어낸다. 붙어 있으면 '/quit' 같은 명령이
            # 명령으로 인식되지 않고 질문으로 흘러간다 — 파일에서 입력을
            # 흘려넣을 때 실제로 겪었다.
            question = input("\n질문> ").strip().lstrip("﻿​")
        except (EOFError, KeyboardInterrupt):
            print("\n종료한다.")
            break

        if not question:
            continue
        if question in ("/quit", "/exit", "quit", "exit", "종료"):
            print("종료한다.")
            break
        if question in ("/help", "help", "?"):
            print(_help_text())
            continue
        if question in ("/templates", "/t"):
            for key in sorted(TEMPLATES):
                print(f"  {key:<28} {TEMPLATES[key].title}")
            continue
        if question in ("/events", "/e"):
            print(_events_text(g))
            continue
        if question.startswith("/save"):
            parts = question.split(maxsplit=1)
            path = Path(parts[1].strip()) if len(parts) > 1 \
                else paths.OUT_DIR / "chat_session.md"
            if not answers:
                print("저장할 문답이 아직 없다.")
                continue
            doc = answer_renderer.render_session(answers, title="질의응답 세션")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(doc, encoding="utf-8")
            print(f"저장: {path} ({len(doc)} 자, 문답 {len(answers)}건)")
            continue
        if question.startswith("/"):
            print(f"알 수 없는 명령: {question}  (/help 참조)")
            continue

        started = time.perf_counter()
        try:
            ans = dispatch.answer(g, question, use_llm=use_llm, model=model)
        except Exception as e:
            # 여기 오는 건 설계상 예상하지 못한 실패다. 세션을 죽이는 대신
            # 무엇이 터졌는지 보여준다 — 조용히 넘기면 사용자는 답이
            # '없다'고 오해한다.
            print(f"\n처리 중 예외: {type(e).__name__}: {e}")
            continue
        answers.append(ans)

        print()
        print(answer_renderer.render_answer(ans))
        print(f"_({time.perf_counter() - started:.1f}s)_")

    if answers:
        print(f"\n문답 {len(answers)}건. "
              f"저장하려면 다시 실행해 `/save 경로` 를 쓴다.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="PCTC 교란 진단 질의응답 (인자 없이 실행하면 대화형)")
    ap.add_argument("question", nargs="?", help="자연어 질문 (없으면 대화형)")
    ap.add_argument("--demo", action="store_true", help="골든셋 질문 일괄 실행")
    ap.add_argument("--out", help="마크다운 저장 경로")
    ap.add_argument("--no-llm", action="store_true",
                    help="LLM 라우팅을 끄고 키워드 폴백만 사용")
    ap.add_argument("--model", default=llm_client.DEFAULT_MODEL,
                    help=f"후보: {', '.join(llm_client.KNOWN_MODELS)}")
    ap.add_argument("--list-models", action="store_true",
                    help="API 키로 사용 가능한 Gemini 모델 목록만 출력")
    args = ap.parse_args()

    if args.list_models:
        try:
            for name in llm_client.list_models():
                print(name)
        except llm_client.LLMUnavailable as e:
            print(f"모델 목록을 가져올 수 없다: {e}", file=sys.stderr)
            return 1
        return 0

    use_llm = not args.no_llm
    if use_llm and not llm_client.available():
        print(f"[안내] {llm_client.describe_backend()} — "
              "키워드 폴백으로 라우팅한다.\n", file=sys.stderr)

    # 인자가 없으면 대화형. 데모나 단발 질문이 아닌 기본 사용 방식이다.
    if not args.demo and not args.question:
        return chat(build_graph(), use_llm=use_llm, model=args.model)

    if use_llm and llm_client.available():
        print(f"[LLM] {llm_client.describe_backend()}\n", file=sys.stderr)

    g = build_graph()
    print(f"그래프 {len(g)} 트리플\n")

    cases = DEMO_QUESTIONS if args.demo else [(args.question, None, True)]

    answers = []
    for question, _, _ in cases:
        ans = dispatch.answer(g, question, use_llm=use_llm, model=args.model)
        answers.append(ans)
        print(answer_renderer.render_answer(ans))
        print()

    all_ok = all(a.ok for a in answers)
    if args.demo:
        print("=" * 68)
        route_hits = answered_hits = 0
        for (question, want_tpl, want_ok), ans in zip(cases, answers):
            got_tpl = ans.decision.template if ans.decision else None
            # 두 축을 따로 센다. 라우팅은 맞고 매핑만 실패한 건은
            # 라우팅 점수에 그대로 반영돼야 한다.
            route_ok = want_tpl is None or got_tpl == want_tpl
            answer_ok = ans.ok == want_ok
            route_hits += route_ok
            answered_hits += answer_ok
            note = "" if ans.ok else f", {ans.failure.kind}"
            print(f"  라우팅 {'PASS' if route_ok else 'FAIL'} / "
                  f"응답 {'PASS' if answer_ok else 'FAIL'}  {question}\n"
                  f"      기대 {want_tpl or '(무관)'} / 실제 {got_tpl or '-'}{note}")
        print("=" * 68)
        by_llm = sum(1 for a in answers
                     if a.decision and a.decision.source == "llm")
        print(f"라우팅 정확도 {route_hits}/{len(cases)} · "
              f"응답 기댓값 일치 {answered_hits}/{len(cases)}")
        print(f"라우팅 출처: LLM {by_llm}건 / 키워드 폴백 {len(cases) - by_llm}건")
        # LLM 을 켰는데 한 건도 안 올라왔다면 정확도 숫자는 폴백 성적이다.
        # 이유를 같이 찍지 않으면 그 숫자를 LLM 성적으로 오독하게 된다.
        reasons = {a.decision.fallback_reason for a in answers
                   if a.decision and a.decision.fallback_reason}
        if use_llm and reasons:
            print(f"  주의: 위 정확도는 폴백 성적이다. LLM 경로 실패 "
                  f"({len(cases) - by_llm}건):")
            for r in sorted(reasons):
                print(f"    - {r[:200]}")
        if use_llm and by_llm:
            # 강제 호출이 꺼졌다면 그 모델은 함수 대신 텍스트로 답할 수 있다.
            # 정확도 숫자만 보면 원인을 못 찾으므로 여기서 같이 알린다.
            caps = llm_client.capabilities(args.model)
            if not caps["forced_call"]:
                print(f"  주의: {args.model} 은 함수 호출 강제(mode=ANY)를 "
                      "받지 않아 텍스트 응답이 섞일 수 있다")
        all_ok = route_hits == answered_hits == len(cases)

    if args.out:
        doc = answer_renderer.render_session(answers)
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc, encoding="utf-8")
        print(f"\n저장: {path} ({len(doc)} 자)")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
