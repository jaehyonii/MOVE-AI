"""
검증 게이트 E1 / E2

`build_ontology.VALIDATION_QUERIES` 를 **재사용**한다(복제하지 않는다).
쿼리 문자열을 여기 다시 적으면 스키마가 바뀔 때 한쪽만 고쳐지고, 게이트는
낡은 기준으로 계속 '통과'를 내보내게 된다. 그래서 키로 끌어다 쓰고,
키가 없으면 즉시 예외로 죽인다.

게이트 구분
  E1 (구조 무결성): 노출 판정에 필요한 필수 속성/대응 관계가 빠졌는가.
     빠져 있으면 노출 쿼리가 조용히 0건을 내므로, '영향 없음'과 구분되지 않는다.
  E2 (전파유형 정합성): RouteCrisis 로 분류됐는데 요충지를 경유하지 않는 사건.
     경로위기는 정의상 Chokepoint 를 지나야 한다.

주의: build_ontology 에는 E1 이라는 이름의 쿼리가 없다. 위 3개 쿼리를 E1 로
묶은 것은 이 파일의 판단이며, E1 의 공식 정의가 정해지면 _E1_KEYS 만 고치면 된다.
"""

from __future__ import annotations

from dataclasses import dataclass

from rdflib import Graph, Literal

import build_ontology as bo

# build_ontology.VALIDATION_QUERIES 의 키. 오타 시 즉시 KeyError 로 죽는다.
#
# E2 가 두 개인 이유: 전파유형은 클러스터에 붙기도 하고(기존 데이터) 사건에
# 직접 붙기도 한다(추출로 새로 생긴 사건은 아직 클러스터가 없다).
# 앞의 규칙만 쓰면 후자가 통째로 검사망 밖에 남는다.
_E2_KEYS = [
    "E2 경로위기인데 요충지를 경유하지 않는 사건",
    "E2b 사건에 직접 붙은 경로위기인데 요충지를 경유하지 않음",
]
_E1_KEYS = [
    "기항 순번이 없는 PortCall",
    "확신 수준이 없는 Voyage",
    "구간 순번과 대응하는 기항이 없는 항차",
]


@dataclass
class Violation:
    gate: str
    rule: str
    subject: str            # 위반 개체 (URI 로컬명)
    detail: str = ""

    def __str__(self) -> str:
        tail = f" ({self.detail})" if self.detail else ""
        return f"[{self.gate}] {self.rule}: {self.subject}{tail}"


@dataclass
class GateResult:
    gate: str
    description: str
    violations: list[Violation]

    @property
    def passed(self) -> bool:
        return not self.violations


def _local(value) -> str:
    return str(value).split("#")[-1]


def _run_query(g: Graph, key: str) -> list[tuple]:
    """VALIDATION_QUERIES 에서 키로 꺼내 실행한다."""
    if key not in bo.VALIDATION_QUERIES:
        raise KeyError(
            f"build_ontology.VALIDATION_QUERIES 에 '{key}' 가 없다. "
            f"쿼리 이름이 바뀌었다면 gates/validate.py 의 키도 함께 고쳐야 한다.")
    return [tuple(r) for r in g.query(bo.VALIDATION_QUERIES[key])]


def gate_e1(g: Graph) -> GateResult:
    """E1 - 노출 판정에 필요한 구조가 갖춰졌는가."""
    violations: list[Violation] = []
    for key in _E1_KEYS:
        for row in _run_query(g, key):
            violations.append(Violation(
                gate="E1",
                rule=key,
                subject=_local(row[0]),
                detail=" ".join(_local(v) for v in row[1:]),
            ))
    return GateResult("E1", "구조 무결성 (필수 속성 / 구간-기항 대응)", violations)


def gate_e2(g: Graph) -> GateResult:
    """E2 - RouteCrisis 사건이 실제로 요충지를 때리는가."""
    violations = [
        Violation(gate="E2", rule=key, subject=_local(row[0]))
        for key in _E2_KEYS
        for row in _run_query(g, key)
    ]
    return GateResult("E2", "전파유형 정합성 (RouteCrisis <-> Chokepoint)", violations)


def gate_a3(g: Graph) -> GateResult:
    """A3 - verified 표기가 실제 출처 규칙과 일치하는가."""
    from verification import qualifies

    violations = []
    for event in g.subjects(bo.PCTC.verificationState, Literal("verified")):
        if not qualifies(g, event):
            violations.append(Violation(
                gate="A3",
                rule="공식 출처 1건 또는 독립 출처 2건",
                subject=_local(event),
            ))
    return GateResult("A3", "출처 교차검증", violations)


GATES = [gate_e1, gate_e2, gate_a3]


def run_all(g: Graph) -> list[GateResult]:
    return [gate(g) for gate in GATES]


def all_passed(results: list[GateResult]) -> bool:
    return all(r.passed for r in results)
