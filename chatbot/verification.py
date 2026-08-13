"""뉴스 사건의 출처 검증, 수명주기 갱신, 화면용 근거 조회.

LLM 은 기사에서 사건 후보를 추출하지만 사건을 확정하지 않는다. 확정 규칙은
그래프에 연결된 출처 등급과 독립 출처 수만 사용한다.

검증 완료 조건
  - 1등급 공식 출처가 하나 이상이거나
  - 서로 다른 출처가 둘 이상이고 그중 2등급 이상 출처가 하나 이상일 것
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from rdflib import Graph, Literal, RDF, RDFS, URIRef

import build_ontology as bo
from run_cq import PREFIXES


def _local(value) -> str:
    return str(value).split("#")[-1]


def _int(value, default: int = 3) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _dt(value) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def evidence_for_event(g: Graph, event: URIRef | str) -> list[dict[str, str | None]]:
    event_ref = event if isinstance(event, URIRef) else bo.PCTC[str(event)]
    query = PREFIXES + """
        SELECT ?headline ?sourceName ?sourceTier ?publishedAt
               ?articleUrl ?evidenceQuote WHERE {
          ?article a pctc:NewsArticle ;
                   pctc:reportsEvent ?event ;
                   pctc:headline ?headline ;
                   pctc:publishedAt ?publishedAt ;
                   pctc:publishedBy ?source .
          ?source pctc:sourceName ?sourceName ; pctc:sourceTier ?sourceTier .
          OPTIONAL { ?article pctc:articleUrl ?articleUrl }
          OPTIONAL { ?article pctc:evidenceQuote ?evidenceQuote }
        }"""
    rows = []
    for row in g.query(query, initBindings={"event": event_ref}):
        rows.append({
            "headline": str(row.headline),
            "sourceName": str(row.sourceName),
            "sourceTier": str(row.sourceTier),
            "publishedAt": str(row.publishedAt),
            "articleUrl": None if row.articleUrl is None else str(row.articleUrl),
            "evidenceQuote": None if row.evidenceQuote is None else str(row.evidenceQuote),
        })
    rows.sort(key=lambda item: (
        _int(item["sourceTier"]),
        -(int("".join(filter(str.isdigit, item["publishedAt"] or ""))[:14] or "0")),
        item["sourceName"] or "",
    ))
    return rows


def qualifies(g: Graph, event: URIRef | str) -> bool:
    evidence = evidence_for_event(g, event)
    if any(_int(row["sourceTier"]) == 1 for row in evidence):
        return True
    sources = {row["sourceName"] for row in evidence if row["sourceName"]}
    return len(sources) >= 2 and any(_int(row["sourceTier"]) <= 2 for row in evidence)


def recompute(g: Graph) -> dict[str, int]:
    """모든 사건의 검증 상태를 다시 계산하고 상태별 건수를 반환한다."""
    counts = {"verified": 0, "candidate": 0}
    events = set(g.subjects(RDF.type, bo.PCTC.DisruptionEvent))
    for event in events:
        g.remove((event, bo.PCTC.verificationState, None))
        state = "verified" if qualifies(g, event) else "candidate"
        g.add((event, bo.PCTC.verificationState, Literal(state)))
        counts[state] += 1
    return counts


def refresh_lifecycle(g: Graph, now: datetime | None = None) -> int:
    """종료 시각 또는 마지막 보도 시각이 지난 사건을 resolved 로 바꾼다."""
    now = now or datetime.now(timezone.utc)
    stale_hours = int(os.environ.get("PCTC_EVENT_STALE_HOURS", "72"))
    cutoff = now - timedelta(hours=stale_hours)
    resolved = 0

    for event in set(g.subjects(RDF.type, bo.PCTC.DisruptionEvent)):
        end = _dt(g.value(event, bo.PCTC.eventEnd))
        evidence = evidence_for_event(g, event)
        published = [_dt(row["publishedAt"]) for row in evidence]
        published = [value for value in published if value is not None]
        stale = end is None and published and max(published) < cutoff
        if (end is not None and end < now) or stale:
            g.remove((event, bo.PCTC.eventStatus, None))
            g.add((event, bo.PCTC.eventStatus, Literal("resolved")))
            resolved += 1
    return resolved


def active_events(g: Graph, *, require_verified: bool) -> list[dict[str, str | None]]:
    query = PREFIXES + """
        SELECT DISTINCT ?event ?eventLabel ?observedType ?targetName
                        ?eventStart ?eventEnd ?eventStatus
                        ?clusterLabel ?lifecycleState WHERE {
          ?event a pctc:DisruptionEvent ;
                 rdfs:label ?eventLabel ;
                 pctc:affects ?target ;
                 pctc:eventStart ?eventStart ;
                 pctc:eventStatus ?eventStatus .
          FILTER(?eventStatus != "resolved")
          ?target pctc:placeName ?targetName .
          ?event a ?observedType .
          ?observedType rdfs:subClassOf pctc:DisruptionEvent .
          OPTIONAL { ?event pctc:eventEnd ?eventEnd }
          OPTIONAL {
            ?event pctc:belongsToCluster ?cluster .
            ?cluster rdfs:label ?clusterLabel ; pctc:lifecycleState ?lifecycleState .
          }
        } ORDER BY DESC(?eventStart)"""
    items: list[dict[str, str | None]] = []
    for row in g.query(query):
        state = g.value(row.event, bo.PCTC.verificationState)
        if require_verified and str(state or "") != "verified":
            continue
        evidence = evidence_for_event(g, row.event)
        primary = evidence[0] if evidence else {}
        items.append({
            "eventUri": _local(row.event),
            "eventLabel": str(row.eventLabel),
            "observedType": _local(row.observedType),
            "targetName": str(row.targetName),
            "eventStart": str(row.eventStart),
            "eventEnd": None if row.eventEnd is None else str(row.eventEnd),
            "eventStatus": str(row.eventStatus),
            "clusterLabel": None if row.clusterLabel is None else str(row.clusterLabel),
            "lifecycleState": None if row.lifecycleState is None else str(row.lifecycleState),
            "verificationState": None if state is None else str(state),
            "sourceCount": str(len({item["sourceName"] for item in evidence})),
            **primary,
        })
    return items


def evidence_for_answer(g: Graph, entity_uri: str | None,
                        rows: list[dict]) -> list[dict[str, str | None]]:
    events: list[URIRef] = []
    if entity_uri:
        ref = bo.PCTC[entity_uri]
        if (ref, RDF.type, bo.PCTC.DisruptionEvent) in g:
            events.append(ref)

    labels = {str(row.get("eventLabel")) for row in rows if row.get("eventLabel")}
    for label in labels:
        for event in g.subjects(RDFS.label, Literal(label)):
            if (event, RDF.type, bo.PCTC.DisruptionEvent) in g and event not in events:
                events.append(event)

    seen: set[tuple[str | None, str | None]] = set()
    out: list[dict[str, str | None]] = []
    for event in events:
        for item in evidence_for_event(g, event):
            key = (item["articleUrl"], item["headline"])
            if key not in seen:
                seen.add(key)
                out.append(item)
    return out[:10]
