"""
보고서 렌더러

템플릿 쿼리 결과 + 게이트 결과 -> 마크다운 초안.

경계 (CLAUDE.md 절대 원칙):
  - 진단까지만 쓴다. 대체 항만/우회 권고는 만들지 않는다.
  - 여기서 새로 판정하지 않는다. 모든 수치와 판정은 SPARQL 결과에서만 온다.
    이 파일에 조건 분기로 위험도를 매기는 코드가 생기면, 그건 판정 로직이
    보고서 계층으로 새어나온 것이다.
  - 산출물은 초안이다. 자동 송부하지 않는다.
"""

from __future__ import annotations

from gates.validate import GateResult

_NA = "-"


def _fmt(value) -> str:
    if value in (None, ""):
        return _NA
    s = str(value)
    if "#" in s:
        s = s.split("#")[-1]
    # 2026-08-02T20:00:00 -> 2026-08-02 20:00
    if "T" in s and len(s) >= 16 and s[:4].isdigit():
        return s.replace("T", " ")[:16]
    return s


def _table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return "_(해당 없음)_\n"
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out) + "\n"


def _section_event(summary: list[dict]) -> str:
    if not summary:
        return "## 1. 사건 요약\n\n_(사건 메타데이터를 찾지 못했다)_\n"

    # observedType 이 여러 행으로 갈라지므로 첫 행을 기준으로 쓰고 유형만 모은다.
    head = summary[0]
    types = sorted({_fmt(r.get("observedType")) for r in summary
                    if r.get("observedType")})
    lines = [
        "## 1. 사건 요약\n",
        f"- **사건**: {_fmt(head.get('eventLabel'))}",
        f"- **관측 유형**: {', '.join(types) if types else _NA}",
        f"- **영향 지점**: {_fmt(head.get('targetName'))}",
        f"- **기간**: {_fmt(head.get('eventStart'))} ~ {_fmt(head.get('eventEnd'))}"
        f" (상태: {_fmt(head.get('eventStatus'))})",
        f"- **클러스터**: {_fmt(head.get('clusterLabel'))}"
        f" / 수명주기 {_fmt(head.get('lifecycleState'))}"
        f" / 전파유형 {_fmt(head.get('propType'))}",
    ]
    return "\n".join(lines) + "\n"


def _section_exposure(exposure: list[dict], chokepoint: str | None) -> str:
    title = "## 2. 노출 현황\n"
    if chokepoint is None:
        return (title + "\n요충지 통과 기반 노출 판정 대상이 아니다 "
                "(사건이 요충지가 아닌 지점에 발생). 항만 단위 노출 템플릿은 "
                "이번 범위 밖이다.\n")
    if not exposure:
        return (title + f"\n요충지 `{chokepoint}` 기준으로 사건 기간과 통과 예상 시각이 "
                "겹치는 항차가 없다.\n")

    rows = [[_fmt(r["voyageId"]), _fmt(r["vesselName"]), _fmt(r["chokeName"]),
             _fmt(r["etd"]), _fmt(r["transitTime"]), _fmt(r["unitsTotal"])]
            for r in exposure]
    body = _table(["항차", "선박", "요충지", "구간 출항(ETD)",
                   "통과 예상", "적재 대수(합)"], rows)
    return (title + f"\n노출 항차 **{len(exposure)}건**. "
            "판정 기준은 사건 기간과 요충지 통과 예상 시각(±허용오차)의 겹침이다.\n\n"
            + body)


def _section_impact(impact: list[dict]) -> str:
    title = "## 3. 영향 경로\n"
    if not impact:
        return title + "\n노출 항차가 없어 후속 기항·화물 경로가 도출되지 않았다.\n"

    rows = [[_fmt(r["voyageId"]), _fmt(r["seq"]), _fmt(r["portName"]),
             _fmt(r["eta"]), _fmt(r["cargoType"]), _fmt(r["units"]),
             _fmt(r["destName"]), _fmt(r["certainty"])]
            for r in impact]
    body = _table(["항차", "기항 순번", "기항 항만", "입항 예정",
                   "화물", "대수", "최종 수요지", "확신 수준"], rows)

    cargo_rows = [r for r in impact if r.get("destName")]
    dests = sorted({_fmt(r["destName"]) for r in cargo_rows})
    note = (f"\n영향 경로 {len(impact)}행, 이 중 화물이 연결된 행 {len(cargo_rows)}행. "
            f"최종 수요지: {', '.join(dests) if dests else _NA}.\n\n")
    return title + note + body


def _section_evidence(evidence: list[dict], gates: list[GateResult]) -> str:
    lines = ["## 4. 근거\n", "\n### 4.1 보도 근거\n"]
    if evidence:
        rows = [[_fmt(r["headline"]), _fmt(r["sourceName"]),
                 _fmt(r["sourceTier"]), _fmt(r["publishedAt"])]
                for r in evidence]
        lines.append(_table(["표제", "출처", "신뢰 등급", "게재 시각"], rows))
    else:
        lines.append("_(연결된 기사가 없다)_\n")

    lines.append("\n### 4.2 검증 게이트\n")
    rows = [[g.gate, g.description,
             "통과" if g.passed else f"위반 {len(g.violations)}건"]
            for g in gates]
    lines.append(_table(["게이트", "검사 내용", "결과"], rows))

    failed = [v for g in gates for v in g.violations]
    if failed:
        lines.append("\n**위반 상세**\n")
        for v in failed:
            lines.append(f"- {v}")
        lines.append("")
    return "\n".join(lines)


def render_report(
    event_uri: str,
    summary: list[dict],
    exposure: list[dict],
    impact: list[dict],
    evidence: list[dict],
    gates: list[GateResult],
    chokepoint: str | None = None,
) -> str:
    """단일 사건 보고서(마크다운 초안)를 만든다."""
    gates_ok = all(g.passed for g in gates)
    banner = ("게이트 전체 통과" if gates_ok
              else "**게이트 위반 있음 — 아래 판정을 신뢰할 수 없다**")

    parts = [
        f"# 교란 진단 보고서 (초안) — {event_uri}\n",
        f"> 검증 상태: {banner}",
        "> 합성 데이터 기반 파이프라인 검증 산출물이다. 실제 운항 판단에 쓰지 않는다.",
        "> 대응 권고(대체 항만·우회 등)는 서비스 범위 밖이라 포함하지 않는다.\n",
        _section_event(summary),
        _section_exposure(exposure, chokepoint),
        _section_impact(impact),
        _section_evidence(evidence, gates),
        "\n---\n_담당자 승인 전 송부 금지._\n",
    ]
    return "\n".join(parts)


def render_index(reports: list[tuple[str, str]]) -> str:
    """여러 사건 보고서를 하나의 문서로 잇는다."""
    head = ["# 하류 파이프라인 검증 보고서 (합성 데이터)\n",
            f"사건 {len(reports)}건에 대해 템플릿 -> 게이트 -> 보고서를 실행했다.\n",
            "\n".join(f"- {uri}" for uri, _ in reports), "\n"]
    return "\n".join(head) + "\n\n---\n\n".join(body for _, body in reports)
