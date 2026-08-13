"""
하류 파이프라인 vertical slice 실행기

가짜 사건 -> 템플릿 쿼리 -> 게이트 -> 보고서 가 끝까지 도는지 확인한다.
뉴스 수집도 LLM 호출도 없다. 상류를 붙이기 전에 하류만 독립적으로
검증하기 위한 스크립트다(CLAUDE.md "순서 원칙").

단계:
  0. 베이스 온톨로지 빌드 (build_ontology.build() - 수정하지 않는다)
  1. 가짜 사건 오버레이 병합
  2. 게이트 E1/E2
  3. 사건별 템플릿 실행 (요약 / 노출 / 영향 경로 / 근거)
  4. 마크다운 보고서 출력
  5. 음성 대조군: 일부러 깨진 데이터를 넣어 E2 가 실제로 위반을 잡는지 확인
     (게이트가 '항상 통과'만 하면 검증한 게 없다)

사용:
    python run_vertical_slice.py
    python run_vertical_slice.py --out out/report.md
    python run_vertical_slice.py --print-report
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import NamedTuple

from rdflib import Graph

import build_ontology as bo
import paths
from gates import validate as gates
from reporter import render as reporter
from run_cq import PREFIXES
from scenarios import fake_events
from templates import derive as derivers
from templates import registry


def _step(n: int, title: str) -> None:
    print(f"\n[{n}] {title}")


def affected_chokepoint(g: Graph, event_uri: str) -> str | None:
    """
    사건이 때리는 대상 중 Chokepoint 의 로컬명을 돌려준다. 없으면 None.

    EXPOSURE 템플릿의 파라미터를 그래프에서 유도하기 위한 조회다.
    유도한 값도 템플릿 진입 시 화이트리스트 검증을 다시 거친다.
    """
    q = PREFIXES + f"""
        SELECT ?choke WHERE {{
          pctc:{event_uri} pctc:affects ?choke .
          ?choke a pctc:Chokepoint .
        }} LIMIT 1"""
    for row in g.query(q):
        return str(row[0]).split("#")[-1]
    return None


class Diagnosis(NamedTuple):
    event_uri: str
    markdown: str
    exposure_count: int
    impact_count: int


def diagnose_event(g: Graph, event_uri: str,
                   gate_results: list[gates.GateResult]) -> Diagnosis:
    """사건 1건에 대해 템플릿 4종을 돌리고 보고서를 만든다."""
    summary = registry.run(g, "EVENT_SUMMARY", event=event_uri)
    evidence = registry.run(g, "EVIDENCE_BY_EVENT", event=event_uri)
    impact = registry.run(g, "IMPACT_PATH_BY_EVENT", event=event_uri)

    choke = affected_chokepoint(g, event_uri)
    exposure = (registry.run(g, "EXPOSURE_BY_CHOKEPOINT", chokepoint=choke)
                if choke else [])

    print(f"  - {event_uri}: 요약 {len(summary)}행 / 노출 {len(exposure)}행 / "
          f"영향경로 {len(impact)}행 / 근거 {len(evidence)}행"
          f" (요충지: {choke or '해당 없음'})")

    markdown = reporter.render_report(
        event_uri=event_uri, summary=summary, exposure=exposure,
        impact=impact, evidence=evidence, gates=gate_results,
        chokepoint=choke)
    return Diagnosis(event_uri, markdown, len(exposure), len(impact))


def check_parameter_guard(g: Graph) -> bool:
    """
    화이트리스트 검증이 실제로 막는지 확인한다.
    막지 못하면 템플릿 경로가 인젝션에 열려 있다는 뜻이므로 실패로 처리한다.
    """
    cases = [
        ("구문 위반 (공백/중괄호)", {"event": "EVT_X } UNION { ?s ?p ?o"}),
        ("존재하지 않는 개체", {"event": "EVT_DOES_NOT_EXIST"}),
        ("타입 불일치 (요충지를 사건 자리에)", {"event": "SUEZ"}),
    ]
    ok = True
    for label, params in cases:
        try:
            registry.render(g, "EVENT_SUMMARY", **params)
        except registry.ParameterError as e:
            print(f"  - 차단됨: {label} -> {e}")
        else:
            print(f"  - !! 통과해버림: {label}")
            ok = False
    return ok


def check_outlook_horizon(g: Graph) -> bool:
    """
    향후 전망이 '이미 지난 통과 지점'을 걸러내는지 확인한다.

    이 필터가 죽으면 조용히 틀린다: 지나간 사건이 '앞으로 생길 문제'로
    올라오고, 표에는 아무 이상이 없어 보인다. 그래서 양성(걸려야 하는 것)과
    음성(빠져야 하는 것)을 한 그래프에서 동시에 본다.

      기준 시각 2026-08-13
        EVT_SUEZ_20260805 (08-05~08-12)  0138E 통과 08-08  -> 이미 지남
        EVT_REDSEA_20260810 (08-10~08-16) 0142E 통과 08-15 -> 아직 안 지남

    지난 사건을 사건 기준 템플릿(DELAY_BY_EVENT)으로 직접 물으면 0138E 가
    그대로 나와야 한다 — 필터는 '앞으로'라는 질문에만 걸리는 것이지
    데이터가 사라진 게 아니다.
    """
    os.environ[derivers.AS_OF_ENV] = "2026-08-13T09:00:00"
    try:
        outlook = registry.run(g, "FLEET_OUTLOOK")
        past = registry.run(g, "DELAY_BY_EVENT", event="EVT_SUEZ_20260805")
    finally:
        os.environ.pop(derivers.AS_OF_ENV, None)

    ahead = {r["voyageId"] for r in outlook}
    events = {r["eventLabel"] for r in outlook}
    past_hit = {r["voyageId"] for r in past}
    print(f"  향후 전망 대상 항차: {sorted(ahead) or '없음'} "
          f"/ 사건 {sorted(events) or '없음'}")
    print(f"  지난 사건의 지연 전파 대상: {sorted(past_hit) or '없음'}")

    cases = [
        ("아직 안 지난 통과 지점은 잡힌다", "0142E" in ahead),
        ("이미 지난 통과 지점은 빠진다", "0138E" not in ahead),
        ("종료된 사건은 전망에 올라오지 않는다", "수에즈 통항 제한" not in events),
        ("사건을 직접 물으면 그대로 남는다", "0138E" in past_hit),
        ("최소 지연 0 인 행은 남기지 않는다",
         all(int(r["delayHours"]) > 0 for r in outlook)),
    ]
    for label, ok in cases:
        print(f"  - {'OK' if ok else '!!'} {label}")
    return all(ok for _, ok in cases)


def main() -> int:
    ap = argparse.ArgumentParser(description="하류 파이프라인 vertical slice")
    ap.add_argument("--out",
                    default=str(paths.OUT_DIR / "vertical_slice_report.md"))
    ap.add_argument("--print-report", action="store_true",
                    help="보고서 전문을 표준출력에도 찍는다")
    args = ap.parse_args()

    print("=" * 68)
    print("하류 파이프라인 vertical slice (합성 데이터, LLM/뉴스 없음)")
    print("=" * 68)

    _step(0, "베이스 온톨로지 빌드")
    base = bo.build()
    print(f"  베이스 트리플 {len(base)}")

    _step(1, "가짜 사건 오버레이 병합")
    overlay = fake_events.build_overlay()
    result = fake_events.apply_to(base)
    g = result.graph
    print(f"  오버레이 트리플 {len(overlay)} "
          f"(사건 {len(fake_events.FAKE_EVENT_URIS)}건)")
    print(f"  병합 후 전개: 하위클래스 {result.subclass_added} / "
          f"체인 {result.chain_added}")
    print(f"  병합 트리플 {len(g)} (베이스 {len(base)} 는 변형되지 않음)")

    _step(2, "게이트 E1 / E2")
    gate_results = gates.run_all(g)
    for r in gate_results:
        mark = "통과" if r.passed else f"위반 {len(r.violations)}건"
        print(f"  - {r.gate} {r.description}: {mark}")
        for v in r.violations:
            print(f"      {v}")
    gates_ok = gates.all_passed(gate_results)

    _step(3, "템플릿 파라미터 화이트리스트 검증")
    guard_ok = check_parameter_guard(g)

    _step(4, "사건별 템플릿 실행 + 보고서 생성")
    diagnoses = [diagnose_event(g, uri, gate_results)
                 for uri in fake_events.FAKE_EVENT_URIS]

    document = reporter.render_index(
        [(d.event_uri, d.markdown) for d in diagnoses])
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(document, encoding="utf-8")
    print(f"  보고서 저장: {out_path} ({len(document)} 자)")

    _step(5, "향후 전망 - 기준 시각 필터")
    horizon_ok = check_outlook_horizon(g)

    _step(6, "음성 대조군 - 게이트가 위반을 실제로 잡는가")
    broken = fake_events.apply_to(base, include_negative_control=True).graph
    e2 = gates.gate_e2(broken)
    caught = not e2.passed
    print(f"  E2 결과: {'위반 탐지' if caught else '탐지 실패'}")
    for v in e2.violations:
        print(f"      {v}")

    print("\n" + "=" * 68)
    # 요충지 사건은 노출/영향경로가 실제로 나와야 하고,
    # 항만 사건은 요충지 기반 템플릿에서 0건이 나오는 게 정상이다.
    by_uri = {d.event_uri: d for d in diagnoses}
    malacca = by_uri["EVT_MALACCA_20260801"]
    busan = by_uri["EVT_KRPUS_20260810"]
    checks = [
        ("정상 데이터에서 게이트 통과", gates_ok),
        ("파라미터 화이트리스트 차단", guard_ok),
        ("요충지 사건에서 노출 항차 도출", malacca.exposure_count > 0),
        ("요충지 사건에서 영향 경로 도출", malacca.impact_count > 0),
        ("항만 사건은 요충지 템플릿에서 0건 (오탐 없음)",
         busan.exposure_count == 0 and busan.impact_count == 0),
        ("향후 전망이 기준 시각 이후만 남김", horizon_ok),
        ("음성 대조군에서 E2 위반 탐지", caught),
        ("보고서 생성", out_path.exists() and len(document) > 0),
    ]
    for name, ok in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    all_ok = all(ok for _, ok in checks)
    print("=" * 68)
    print("vertical slice: " + ("전 구간 통과" if all_ok else "실패한 검사 있음"))

    if args.print_report:
        print("\n" + document)

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
