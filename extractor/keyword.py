"""
키워드 폴백 추출기 (LLM 없이 도는 경로)

`router/keyword.py` 와 같은 위치의 물건이다. LLM 추출기의 대체재가 아니라
**자격증명 없이도 파이프라인이 끝까지 도는지 확인하기 위한 결정적 경로**이며,
동시에 LLM 추출 정확도를 비교할 하한선(baseline)이다. 이 하한선이 없으면
"LLM 추출 정확도 70%"가 잘한 건지 못한 건지 말할 수 없다.

일부러 멍청하게 유지한다. 여기에 동의어 사전이 붙기 시작하면 두 벌의 추출
로직을 유지하게 되고, 어느 쪽이 틀렸는지 구분할 수 없어진다.

표기 추출은 **그래프에 실재하는 표기만** 훑는다. 새 표기를 만들어내지
않으므로 LLM 경로와 같은 제약(URI 를 짓지 않는다) 아래 있다. 대신 온톨로지에
없는 개체는 원리적으로 못 잡는다 — 그 한계가 곧 커버리지 지표다.
"""

from __future__ import annotations

import re

from rdflib import Graph

from llm.extraction import NO_CLUSTER
from llm.models import ExtractionResult
from mapper.resolve import _name_index, normalize

# 커버리지 신호. 이 사유로 떨어진 건수가 곧 '온톨로지에 없어서 놓친 사건'의
# 규모다. ingest.py 가 무관 기사와 따로 집계한다.
UNKNOWN_ENTITY = "교란은 잡혔으나 그래프에 아는 개체 없음"

# (정규식, observed_type). 위에서부터 먼저 맞는 것을 쓴다.
# 값은 build_ontology.observed_types() 에 있는 것만 쓴다 — 오타가 나면
# ExtractionResult 검증기가 즉시 잡는다.
TYPE_RULES: list[tuple[str, str]] = [
    (r"파업|strike|walkout|노조", "PortStrike"),
    (r"태풍|폭풍|기상|storm|typhoon|cyclone|fog|weather", "WeatherDisruption"),
    (r"공격|피격|나포|미사일|드론|교전|attack|strike[sd]?\s+on|"
     r"seiz|missile|drone|houthi|militant", "ArmedConflict"),
    (r"좌초|충돌|화재|침몰|사고|aground|collision|fire|sank|sinking|"
     r"accident|casualty", "MaritimeAccident"),
    (r"적체|정체|혼잡|대기|congest|backlog|queue|delay", "PortCongestion"),
    (r"제한|통제|금지|규제|봉쇄|restrict|ban|closure|closed|suspend|"
     r"curb|control", "RegulatoryRestriction"),
]

# 요충지를 때리면 경로위기, 항만을 때리면 운송체계위기. 이 대응은 임의가
# 아니라 PROPAGATION_TYPES 의 정의 그대로이며, 어기면 E2 게이트가 잡는다.
_CLASS_TO_PROPAGATION = {
    "Chokepoint": "RouteCrisis",
    "Port": "ShippingSystemCrisis",
}

# 표기를 찾을 클래스와, 찾았을 때 붙일 전파유형. 요충지를 먼저 본다 —
# 요충지 교란이 우리 노출 판정의 중심이고, 한 기사가 둘 다 언급하면
# 요충지 쪽이 더 큰 영향이다.
_ENTITY_CLASSES = ["Chokepoint", "Port"]


def _find_alias(g: Graph, text: str) -> tuple[str, str]:
    """
    그래프에 실재하는 표기 중 기사에 나타나는 것을 고른다.

    (표기, 클래스) 를 돌려준다. 가장 긴 것을 고르는 이유는
    router/keyword.py 와 같다 — 짧은 쪽은 다른 개체의 부분문자열일 수 있다.
    """
    key = normalize(text)
    for cls in _ENTITY_CLASSES:
        hits = [name for _, name in _name_index(g, cls)
                if normalize(name) and normalize(name) in key]
        if hits:
            return max(hits, key=len), cls
    return "", ""


def _find_cluster(g: Graph, text: str) -> str:
    """클러스터 키워드가 기사에 등장하면 그 clusterId 를 힌트로 준다."""
    from run_cq import PREFIXES
    key = normalize(text)
    q = PREFIXES + """
        SELECT ?id ?kw WHERE {
          ?c a pctc:CrisisCluster ; pctc:clusterId ?id ; pctc:clusterKeyword ?kw .
        }"""
    for row in g.query(q):
        if normalize(str(row[1])) in key:
            return str(row[0])
    return NO_CLUSTER


def extract(g: Graph, text: str, *, source_tier: int = 3) -> ExtractionResult:
    """
    기사 텍스트 하나를 구조화 사건으로. 규칙에 안 걸리면 is_relevant=false.

    날짜는 채우지 않는다. 제목에서 날짜를 규칙으로 뽑으려는 시도는 거의
    항상 틀리고, 틀린 시간 창은 노출 판정을 통째로 어긋나게 한다.
    비워두면 하류가 기사 게재 시각으로 대체한다.
    """
    observed, evidence = "", ""
    for pattern, kind in TYPE_RULES:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            observed, evidence = kind, m.group(0)
            break

    alias, cls = _find_alias(g, text)

    # 사건 유형과 대상 개체가 **둘 다** 있어야 관련 있다고 본다. 하나만으로는
    # '수에즈 운하 통행료 인상' 같은 기사가 전부 통과한다.
    #
    # 다만 둘이 빠진 이유를 구분해서 남긴다. '교란 유형은 잡혔는데 아는
    # 개체가 없다'는 무관 기사가 아니라 **온톨로지 커버리지 부족**이고,
    # 이 규칙 기반 추출기의 원리적 한계가 정확히 그 자리다(그래프에 있는
    # 표기만 훑으므로 모르는 개체는 영원히 못 잡는다). 두 경우를 같은
    # '무관'으로 세면 커버리지 구멍이 관련성 정밀도로 위장된다.
    if not observed or not alias:
        if observed and not alias:
            reason = UNKNOWN_ENTITY
        elif alias and not observed:
            reason = "개체는 알지만 교란 유형 미검출"
        else:
            reason = "교란 유형·개체 모두 미검출"
        return ExtractionResult(
            is_relevant=False, source="keyword",
            evidence_span=evidence or text[:80],
            fallback_reason=reason)

    return ExtractionResult(
        is_relevant=True,
        observed_type=observed,
        affected_entity_alias=alias,
        propagation_type=_CLASS_TO_PROPAGATION[cls],
        cluster_hint=_find_cluster(g, text),
        # 1차 출처(운하청·항만청)만 confirmed 로 본다. 규칙 기반 추출이
        # 본문 없이 제목만 보고 확신을 말할 근거는 출처 등급뿐이다.
        certainty_level="confirmed" if source_tier == 1 else "estimated",
        evidence_span=evidence,
        source="keyword",
    )
