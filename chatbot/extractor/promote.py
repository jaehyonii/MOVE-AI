"""
추출 결과 -> 그래프 인스턴스 승격 (ROADMAP 1.4, 게이트 E1/E2)

여기가 "감지는 LLM, 판정은 온톨로지"의 경계선이다. 이 위로는 LLM 이 뽑은
문자열이고, 이 아래로는 URI 를 가진 개체다. 경계를 넘으려면 셋을 통과해야
한다.

    E1  인스턴스 실재  — 표기가 그래프의 개체로 해석되는가 (mapper 역조회)
    E2  전파유형 정합  — RouteCrisis 로 분류됐는데 요충지가 아닌가
    중복 억제          — 같은 사건을 기사마다 새로 만들지 않는가

산출 형식은 `(개체명, 클래스, 속성 dict)` 튜플이다. `build_ontology.INSTANCES`
및 `scenarios.fake_events.FAKE_INSTANCES` 와 같은 형식이라 적재 코드
(`fake_events.load_instances`)를 그대로 재사용한다. 형식을 새로 만들면
가짜 데이터로 검증한 하류 경로와 실데이터 경로가 갈라진다.

URI 이름은 전부 결정론적이다(사건은 대상+날짜, 기사는 URL 해시). 같은
입력을 두 번 돌리면 같은 이름이 나와야 중복 억제가 성립한다.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from rdflib import Graph, Literal

import build_ontology as bo
import logsink
import paths
from extractor.extract import Article
from llm.extraction import NO_CLUSTER
from llm.models import ExtractionResult
from mapper import resolve as mapper
from run_cq import PREFIXES

REJECTED_LOG = paths.EVAL_DIR / "rejected_events.jsonl"

# 표기를 해석할 기대 클래스. 상위 클래스 하나로 훑는 이유: 추출기는 대상이
# 요충지인지 항만인지 말하지 않는다(말하게 하면 그것도 LLM 의 판정이 된다).
# 실제 클래스는 해석된 URI 의 rdf:type 을 그래프에 물어서 정한다.
# 하위클래스 타입이 전개돼 있으므로(materialize_subclass_types) 항만·요충지
# 인스턴스는 모두 GeoEntity 로도 조회된다.
GEO_CLASS = "GeoEntity"

_SAFE = re.compile(r"[^A-Za-z0-9]+")


@dataclass
class Promotion:
    """기사 1건의 승격 결과."""
    article: Article
    result: ExtractionResult
    event_uri: str | None = None
    entity_uri: str | None = None
    instances: list[tuple[str, str, dict]] = field(default_factory=list)
    duplicate: bool = False
    rejected: str = ""          # 기각 사유. 비어 있으면 통과.

    @property
    def ok(self) -> bool:
        return self.event_uri is not None and not self.rejected


def _slug(text: str, limit: int = 24) -> str:
    return _SAFE.sub("", text).upper()[:limit] or "X"


def _article_uri(url: str) -> str:
    """URL 해시 기반. 같은 기사를 두 번 적재해도 같은 이름이 나온다."""
    return "ART_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10].upper()


def _parse_dt(value: str) -> datetime | None:
    """ISO 8601 과 GDELT 의 `20260812T011500Z` 형식을 모두 받는다."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _iso(dt: datetime) -> str:
    """xsd:dateTime 리터럴용. 기존 데이터가 전부 타임존 없는 표기다."""
    return dt.replace(tzinfo=None).isoformat(timespec="seconds")


def _type_of(g: Graph, local_name: str) -> set[str]:
    q = PREFIXES + f"""
        SELECT ?t WHERE {{ pctc:{local_name} a ?t }}"""
    return {str(r[0]).split("#")[-1] for r in g.query(q)}


def _cluster_uri(g: Graph, cluster_id: str) -> str | None:
    """
    clusterId 문자열로 클러스터 URI 를 찾는다.

    값을 f-string 으로 끼워 넣지 않고 `initBindings` 로 바인딩한다.
    cluster_id 는 enum 으로 제약된 LLM 출력이지만, 제약을 신뢰해서 문자열을
    쿼리에 이어 붙이는 습관이 남으면 제약이 없는 다음 필드에서 그대로
    재현된다(CLAUDE.md: 템플릿 경로도 인젝션에서 자유롭지 않다).
    """
    q = PREFIXES + """
        SELECT ?c WHERE {
          ?c a pctc:CrisisCluster ; pctc:clusterId ?id }"""
    rows = list(g.query(q, initBindings={"id": Literal(cluster_id)}))
    return str(rows[0][0]).split("#")[-1] if rows else None


def _touches_chokepoint(g: Graph, local_name: str, types: set[str]) -> bool:
    """
    E2 의 '요충지에 닿는가' 판정. 사후 게이트와 **같은 기준**이어야 한다.

    기준이 갈리면 승격은 통과시켰는데 게이트가 위반으로 잡거나(적재 후
    영원히 FAIL), 반대로 승격이 막았는데 게이트는 문제없다고 하는(사유를
    설명할 수 없는 기각) 상태가 된다. 쿼리 문자열을 공유하지 못하는 이유는
    이쪽이 개체 1개를 보는 판정이고 저쪽이 그래프 전체를 훑는 검사라
    형태가 다르기 때문이며, 그래서 조건을 여기 주석으로 못박아 둔다:
      요충지이거나, 요충지를 품은 해역이거나.
    """
    if "Chokepoint" in types:
        return True
    if "SeaArea" not in types:
        return False
    q = PREFIXES + f"""
        ASK {{ pctc:{local_name} pctc:containsChokepoint ?cp .
               ?cp a pctc:Chokepoint }}"""
    return bool(g.query(q).askAnswer)


def _event_exists(g: Graph, local_name: str) -> bool:
    q = PREFIXES + f"""ASK {{ pctc:{local_name} a pctc:DisruptionEvent }}"""
    return bool(g.query(q).askAnswer)


def log_rejected(promotion: Promotion, path: Path = REJECTED_LOG) -> None:
    """
    기각을 jsonl 로 누적한다.

    미매칭 로그와 같은 이유로 버리지 않는다. 기각 사유별 분포가 곧
    '추출기가 어디서 틀리는가'이고, E2 기각이 몰리면 그건 모델이 아니라
    프롬프트의 전파유형 설명을 고쳐야 한다는 신호다.
    """
    logsink.append(path, {
        "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reason": promotion.rejected,
        "url": promotion.article.url,
        "title": promotion.article.title,
        "source": promotion.result.source,
        "observed_type": promotion.result.observed_type,
        "alias": promotion.result.affected_entity_alias,
        "propagation_type": promotion.result.propagation_type,
        "evidence_span": promotion.result.evidence_span,
    })


def promote(g: Graph, article: Article, result: ExtractionResult, *,
            log_misses: bool = True) -> Promotion:
    """추출 결과 하나를 인스턴스 선언으로 바꾼다. 그래프는 변형하지 않는다."""
    out = Promotion(article=article, result=result)

    if not result.is_relevant:
        out.rejected = "무관 기사"
        return out

    # 관련은 있는데 대상 지점을 특정하지 않은 기사. '이란 정세 속 선박 공격
    # 증가' 같은 것들이 여기 온다. 미매칭 로그에는 넣지 않는다 — 그 로그는
    # '온톨로지에 추가할 이름 목록'이고, 빈 표기는 추가할 이름이 아니다.
    # E1 미매칭과 섞이면 확장 대상 목록이 빈 줄로 오염된다.
    if not result.affected_entity_alias.strip():
        out.rejected = "대상 개체 미특정 (관련 기사이나 지점을 지목하지 않음)"
        return out

    # --- E1: 표기가 그래프의 개체로 해석되는가 --------------------------
    found = mapper.resolve(g, result.affected_entity_alias, GEO_CLASS)
    if not found.ok:
        out.rejected = f"E1 미매칭: {found.reason}"
        if log_misses:
            mapper.log_unmatched(found, question=article.title)
        return out
    out.entity_uri = found.uri
    entity_types = _type_of(g, found.uri)

    # --- E2: 경로위기라면 대상이 요충지여야 한다 ------------------------
    # 그래프 전체를 훑는 gates.gate_e2 와 같은 규칙을 승격 **전에** 한 개체에
    # 적용한 것이다. 사후 게이트만 두면 위반 사건이 이미 그래프에 들어간
    # 뒤에 발견되고, ROADMAP 이 정한 '분류 기각' 이 불가능해진다.
    # 사후 게이트는 그대로 남긴다 — 이쪽이 뚫려도 잡히도록.
    if result.propagation_type == "RouteCrisis" and \
            not _touches_chokepoint(g, found.uri, entity_types):
        out.rejected = (f"E2 위반: RouteCrisis 인데 {found.uri} 는 요충지도, "
                        f"요충지를 품은 해역도 아니다 "
                        f"({', '.join(sorted(entity_types))})")
        return out

    # --- 시각 결정 -----------------------------------------------------
    # 기사에 시작 시각이 없으면 게재 시각으로 대체한다. 추출기에게
    # 지어내게 하는 것보다 낫다 — 게재 시각은 최소한 관측 가능한 사실이고,
    # 근거를 되짚을 때 '어디서 왔는지' 설명된다.
    start = _parse_dt(result.event_start) or _parse_dt(article.seendate)
    if start is None:
        out.rejected = "시작 시각을 정할 수 없다 (기사 게재 시각도 없음)"
        return out
    end = _parse_dt(result.event_end_estimate)

    props: dict = {
        "label": f"{article.title[:60]}",
        "affects": found.uri,
        "hasPropagationType": result.propagation_type,
        "eventStart": _iso(start),
        "certaintyLevel": result.certainty_level,
        # 출처 검증은 모든 기사가 합쳐진 뒤 결정론적으로 다시 계산한다.
        # 개별 기사 단계에서 verified 로 올리면 첫 기사 한 건만으로 확정된다.
        "verificationState": "candidate",
    }
    if end is not None:
        props["eventEnd"] = _iso(end)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        props["eventStatus"] = "resolved" if end.replace(
            tzinfo=None) < now else "ongoing"
    else:
        props["eventStatus"] = "ongoing"

    if result.cluster_hint and result.cluster_hint != NO_CLUSTER:
        cluster = _cluster_uri(g, result.cluster_hint)
        if cluster:
            props["belongsToCluster"] = cluster
        # 못 찾아도 기각하지 않는다. 클러스터는 사건 성립의 필수 조건이
        # 아니라 묶음 메타데이터이고, 없으면 E2b 가 사건 자체를 검사한다.

    # 같은 지점·같은 날에도 파업과 충돌은 서로 다른 사건이다. 개체와 날짜만
    # 쓰면 두 사건의 기사가 한 URI에 합쳐져 A3 복수 출처를 거짓으로 통과한다.
    event_uri = (
        f"EVT_{_slug(found.uri)}_{_slug(result.observed_type)}_"
        f"{start.strftime('%Y%m%d')}"
    )
    out.event_uri = event_uri
    out.duplicate = _event_exists(g, event_uri)

    instances: list[tuple[str, str, dict]] = []
    if not out.duplicate:
        instances.append((event_uri, result.observed_type, props))

    # --- 증거 (출처 / 기사) --------------------------------------------
    # 중복 사건이어도 기사는 붙인다. 같은 사건을 여러 매체가 보도한 사실이
    # 곧 A3(복수 출처) 게이트의 입력이 된다.
    source_uri = "SRC_" + _slug(article.domain)
    instances.append((source_uri, "Source", {
        "sourceName": article.domain, "sourceTier": article.sourceTier}))
    instances.append((_article_uri(article.url), "NewsArticle", {
        "headline": article.title[:200],
        "articleUrl": article.url,
        "evidenceQuote": result.evidence_span[:500],
        "publishedBy": source_uri,
        "publishedAt": _iso(_parse_dt(article.seendate) or start),
        "reportsEvent": event_uri,
    }))

    out.instances = instances
    return out


def promote_many(g: Graph, pairs: list[tuple[Article, ExtractionResult]], *,
                 log_misses: bool = True) -> list[Promotion]:
    """
    여러 건을 순차 승격한다.

    그래프를 누적해가며 처리하는 이유: 앞 기사가 만든 사건을 뒤 기사가
    중복으로 인식해야 한다. 전부 원본 그래프 기준으로 판정하면 같은 사건이
    기사 수만큼 생긴다(ROADMAP 1.5 의 '중복 사건 생성률').
    """
    from scenarios.fake_events import load_instances

    working = Graph()
    bo._bind(working)
    for triple in g:
        working.add(triple)

    out: list[Promotion] = []
    for article, result in pairs:
        p = promote(working, article, result, log_misses=log_misses)
        if p.rejected and log_misses:
            log_rejected(p)
        if p.instances:
            load_instances(working, p.instances)
            bo.materialize_subclass_types(working)
        out.append(p)
    return out


def apply_promotions(base: Graph, promotions: list[Promotion]) -> Graph:
    """승격 결과를 베이스에 얹은 새 그래프를 만든다. 베이스는 변형하지 않는다."""
    from scenarios.fake_events import load_instances

    merged = Graph()
    bo._bind(merged)
    for triple in base:
        merged.add(triple)
    for p in promotions:
        if p.instances:
            load_instances(merged, p.instances)
    bo.materialize_subclass_types(merged)
    bo.materialize_property_chains(merged)
    return merged
