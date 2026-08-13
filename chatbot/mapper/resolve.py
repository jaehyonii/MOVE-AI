"""
alias -> URI 매핑

LLM 은 URI 를 만들지 않는다(CLAUDE.md 절대 원칙). 질문에 나온 표기(alias)
문자열만 받아서, URI 결정은 여기서 그래프 역조회로 한다. 그래야
'온톨로지에 없는 개체' 와 'LLM 이 이름을 지어냄' 이 구분되고,
미매칭 로그가 커버리지 지표로서 오염되지 않는다.

매칭 규칙
  1. 후보 수집: 기대 클래스의 인스턴스가 가진 표기 리터럴 전부.
     `hasAlias` 가 1순위지만 그것만 보면 안 된다 — 베이스 인스턴스의 항만·
     수요지에는 `hasAlias` 가 없고 `placeName` 만 있으며, 항차는 `voyageId`,
     사건은 `rdfs:label` 로만 불린다. 클래스마다 '이름이 사는 자리'가 다르다.
  2. 정규화 후 완전일치 -> 부분일치 순으로 좁힌다. 정규화는 소문자화 +
     공백/하이픈 제거뿐이다. 그 이상 손대면(형태소 분해 등) 매칭이 왜
     됐는지 설명할 수 없어진다.
  3. 후보가 정확히 1개일 때만 매칭으로 인정한다. 2개 이상이면 모호로
     기록하고 실패시킨다. 조용히 하나를 고르면 틀린 답이 확신에 찬 얼굴로
     나온다.

`ASK` 화이트리스트 검증(templates.registry.validate_param)은 여기서 하지
않는다. 여기서 나온 URI 도 템플릿 진입 시 다시 검증받는다 — 이 모듈을
믿고 검증을 건너뛰면 방어선이 하나로 줄어든다.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from rdflib import Graph

import logsink
import paths
from run_cq import PREFIXES

# 개체 이름이 실릴 수 있는 자리. 클래스별로 분기하지 않고 전부 UNION 으로
# 훑는다 — 새 클래스가 생겼을 때 여기를 고쳐야 한다는 걸 잊으면 조용히
# 매칭률만 떨어지기 때문이다.
_NAME_PREDICATES = [
    "pctc:hasAlias",
    "pctc:placeName",
    "rdfs:label",
    "pctc:voyageId",
    "pctc:vesselName",
    "pctc:clusterId",
    # 고객사는 이름이 placeName 도 label 도 아닌 customerName 에 산다.
    # v0.4 로 Customer 가 파라미터 클래스가 되면서 필요해졌다. 이름 자리가
    # 있는 클래스를 전부 넣지는 않는다(BookingLot 의 lotId 등) — 파라미터로
    # 쓰이지 않는 클래스까지 색인하면 동명이의 후보만 늘어난다.
    "pctc:customerName",
]

UNMATCHED_LOG = paths.EVAL_DIR / "unmatched_alias.jsonl"

_NORMALIZE_STRIP = re.compile(r"[\s\-_·]+")


def normalize(text: str) -> str:
    """비교용 정규화. 소문자화 + 공백/하이픈/가운뎃점 제거까지만 한다."""
    return _NORMALIZE_STRIP.sub("", text.strip().lower())


@dataclass
class ResolveResult:
    alias: str
    expected_class: str
    uri: str | None = None
    matched_on: str | None = None       # 실제로 일치한 표기 리터럴
    candidates: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.uri is not None


def _name_index(g: Graph, expected_class: str) -> list[tuple[str, str]]:
    """기대 클래스 인스턴스의 (URI 로컬명, 표기) 쌍을 모은다."""
    union = " UNION ".join(f"{{ ?x {p} ?name }}" for p in _NAME_PREDICATES)
    q = PREFIXES + f"""
        SELECT DISTINCT ?x ?name WHERE {{
          ?x a pctc:{expected_class} .
          {union}
        }}"""
    out = []
    for row in g.query(q):
        out.append((str(row[0]).split("#")[-1], str(row[1])))
    return out


def resolve(g: Graph, alias: str, expected_class: str) -> ResolveResult:
    """표기 하나를 기대 클래스 안에서 URI 로 해석한다."""
    result = ResolveResult(alias=alias, expected_class=expected_class)
    key = normalize(alias)
    if not key:
        result.reason = "빈 표기"
        return result

    index = _name_index(g, expected_class)
    if not index:
        result.reason = f"pctc:{expected_class} 인스턴스가 그래프에 없다"
        return result

    exact = {(uri, name) for uri, name in index if normalize(name) == key}
    hits = exact
    if not hits:
        # 부분일치는 양방향으로 본다. '수에즈' -> '수에즈 운하' 와
        # '수에즈운하 통항' -> '수에즈운하' 를 모두 잡아야 한다.
        hits = {(uri, name) for uri, name in index
                if key in normalize(name) or normalize(name) in key}

    uris = {uri for uri, _ in hits}
    if len(uris) == 1:
        uri = uris.pop()
        result.uri = uri
        result.matched_on = next(name for u, name in hits if u == uri)
        return result

    result.candidates = sorted(uris)
    result.reason = ("동명이의 후보 다수" if uris else "일치하는 표기 없음")
    return result


def log_unmatched(result: ResolveResult, question: str = "",
                  path: Path = UNMATCHED_LOG) -> None:
    """
    미매칭을 jsonl 로 누적한다.

    버리지 않는 이유: 이 로그가 온톨로지의 다음 확장 대상 목록이자
    커버리지 지표다. 조용히 실패하면 '영향 없음' 과 구분되지 않는다.
    """
    logsink.append(path, {
        "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "alias": result.alias,
        "expected_class": result.expected_class,
        "reason": result.reason,
        "candidates": result.candidates,
        "question": question,
    })
