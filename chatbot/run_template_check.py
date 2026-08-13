"""
템플릿 회귀 검사 — 23종이 실제로 행을 내는가

    python run_template_check.py

`run_vertical_slice.py` 가 '사건 -> 자산' 경로를 관통 검증한다면, 여기는
**템플릿 하나하나가 파라미터를 받아 실제로 결과를 내는지**를 본다. 둘을
나눈 이유: 관통 검증은 시나리오 하나를 깊게 보고, 이건 표면을 넓게 본다.
템플릿을 늘릴 때 조용히 죽는 건 후자 쪽이다.

**0건은 실패로 센다.** 템플릿이 문법적으로 멀쩡한데 조인이 하나 어긋나
아무것도 안 나오는 상태는 예외를 던지지 않는다. 이 프로젝트에서 가장
비싼 실패가 그것이라("영향 없음"과 구분되지 않는다) 여기서는 침묵을
통과로 세지 않는다.

음성 대조군을 함께 둔다. 제약 판정 템플릿이 늘 "적합"만 내면 그건 검사가
아니라 장식이다 — 흘수 초과 선박과 제약값이 등록되지 않은 요충지가
실제로 다른 값으로 나오는 것까지 확인한다.
"""

from __future__ import annotations

import sys

from rdflib import Graph

import paths
from templates.registry import TEMPLATES, run

# (라벨, 템플릿 키, 파라미터, 기대 조건 또는 None)
#   기대 조건: rows -> (통과 여부, 설명)
CASES: list[tuple[str, str, dict, object]] = [
    # --- 사건 기준 (기존 13종 중 파라미터를 받는 것들) ---
    ("요충지 노출", "EXPOSURE_BY_CHOKEPOINT", {"chokepoint": "SUEZ"}, None),
    ("사건 영향 경로", "IMPACT_PATH_BY_EVENT",
     {"event": "EVT_SUEZ_20260805"}, None),
    ("지연 하한선", "DELAY_BY_EVENT", {"event": "EVT_SUEZ_20260805"}, None),
    ("약관 조항", "CONTRACT_RISK_BY_EVENT",
     {"event": "EVT_SUEZ_20260805"}, None),
    ("사건 요약", "EVENT_SUMMARY", {"event": "EVT_SUEZ_20260805"}, None),
    ("근거 기사", "EVIDENCE_BY_EVENT", {"event": "EVT_SUEZ_20260805"}, None),
    ("요충지 경유 항로", "ROUTES_BY_CHOKEPOINT", {"chokepoint": "SUEZ"}, None),
    ("기항 일정", "PORTCALLS_BY_VOYAGE", {"voyage": "VOY_2026_0138"}, None),
    ("적재 화물", "CARGO_BY_VOYAGE", {"voyage": "VOY_2026_0138"}, None),
    ("수요지 -> 요충지", "CHOKEPOINTS_BY_DESTINATION",
     {"destination": "MKT_EU_NORTH"}, None),
    ("사건 목록", "ACTIVE_EVENTS", {}, None),

    # --- v0.4: 사건 없이 성립하는 템플릿 ---
    ("항만 흘수 대조", "VESSEL_PORT_FIT", {"port": "PORT_DEBRV"}, None),
    ("요충지 통항 대조", "CHOKEPOINT_TRANSIT_FIT", {"chokepoint": "SUEZ"}, None),
    ("취급 제한 충돌", "CARGO_PORT_RESTRICTION", {}, None),
    ("납기 여유", "CARGO_BUFFER_BY_VOYAGE", {"voyage": "VOY_2026_0138"}, None),
    ("적용 규제", "COMPLIANCE_BY_VOYAGE", {"voyage": "VOY_2026_0138"}, None),
    ("선석 슬롯", "BERTH_SLOTS_BY_PORT", {"port": "PORT_DEBRV"}, None),
    ("고객사 선적 건", "CUSTOMER_BOOKINGS", {"customer": "CUST_ALPHA"}, None),
    ("통지 이력", "NOTIFICATION_HISTORY", {"customer": "CUST_ALPHA"}, None),
    ("계획 대비 실제", "PLAN_VS_ACTUAL_BY_VOYAGE",
     {"voyage": "VOY_2026_0121"}, None),
    ("판정 정확도", "ASSESSMENT_ACCURACY", {}, None),

    # --- 음성 대조군 ---
    ("음성: 흘수 초과 선박이 구분된다", "VESSEL_PORT_FIT",
     {"port": "PORT_DEBRV"},
     lambda rows: ({r["fit"] for r in rows} == {"적합", "흘수 초과"},
                   f"판정값 {sorted({r['fit'] for r in rows})}")),
    ("음성: 제약 미등록 요충지가 '적합'으로 새지 않는다",
     "CHOKEPOINT_TRANSIT_FIT", {"chokepoint": "BABELMANDEB"},
     lambda rows: (all(r["fit"] == "제약 미등록" for r in rows),
                   f"판정값 {sorted({r['fit'] for r in rows})}")),
    ("음성: 실제 시각 없는 기항은 편차가 비어 있다",
     "PLAN_VS_ACTUAL_BY_VOYAGE", {"voyage": "VOY_2026_0138"},
     lambda rows: (all(r["etaDiffHours"] is None for r in rows),
                   "0138E 는 아직 실적이 없다")),
    ("음성: 납기 여유가 화물마다 다르다", "CARGO_BUFFER_BY_VOYAGE",
     {"voyage": "VOY_2026_0138"},
     lambda rows: (len({r["bufferDays"] for r in rows}) > 1,
                   f"여유 {sorted(r['bufferDays'] for r in rows)}")),
]


def main() -> int:
    g = Graph()
    g.parse(str(paths.ONTOLOGY_TTL), format="turtle")

    covered = {key for _, key, _, _ in CASES}
    uncovered = sorted(set(TEMPLATES) - covered)

    failures: list[str] = []
    for label, key, params, expect in CASES:
        try:
            rows = run(g, key, **params)
        except Exception as e:                      # noqa: BLE001
            print(f"  FAIL  {label} — {type(e).__name__}: {e}")
            failures.append(label)
            continue

        if not rows:
            print(f"  FAIL  {label} — 0건 (조용한 실패)")
            failures.append(label)
            continue

        if expect is None:
            print(f"  PASS  {label} — {len(rows)}행")
            continue

        ok, detail = expect(rows)
        print(f"  {'PASS' if ok else 'FAIL'}  {label} — {detail}")
        if not ok:
            failures.append(label)

    print("=" * 68)
    if uncovered:
        # 실패로 세지 않는다. 향후 전망 계열은 기준 시각에 따라 정상적으로
        # 0건이 되므로 이 검사의 '0건 = 실패' 규칙과 맞지 않고,
        # `run_vertical_slice.py` 가 따로 본다.
        print(f"  (참고) 여기서 안 보는 템플릿: {', '.join(uncovered)}")
    if failures:
        print(f"템플릿 검사 실패 {len(failures)}건: {', '.join(failures)}")
        return 1
    print(f"템플릿 검사 {len(CASES)}/{len(CASES)} 통과 "
          f"(등록 템플릿 {len(TEMPLATES)}종)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
