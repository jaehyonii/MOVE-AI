"""실뉴스 운영 경로의 네트워크 없는 회귀 검사."""

from __future__ import annotations

import sys

from rdflib import Literal, RDF

import build_ontology as bo
import production
import verification
from gates import validate as gates
from scenarios.fake_events import load_instances


def check(name: str, condition: bool, detail: str = "") -> None:
    if not condition:
        raise AssertionError(f"{name}: {detail}")
    print(f"PASS {name}" + (f" - {detail}" if detail else ""))


def main() -> int:
    graph = production.reference_graph()
    check("운영 기준 그래프에 합성 사건 없음",
          not list(graph.subjects(predicate=RDF.type,
                                  object=bo.PCTC.DisruptionEvent)))

    load_instances(graph, [
        ("EVT_LIVE_TEST", "RegulatoryRestriction", {
            "label": "검증용 실뉴스 사건",
            "affects": "SUEZ",
            "hasPropagationType": "RouteCrisis",
            "eventStart": "2099-08-13T00:00:00",
            "eventStatus": "ongoing",
            "verificationState": "candidate",
        }),
        ("EVT_UNVERIFIED_TEST", "ArmedConflict", {
            "label": "단일 미확인 보도",
            "affects": "MALACCA",
            "hasPropagationType": "RouteCrisis",
            "eventStart": "2099-08-13T00:00:00",
            "eventStatus": "ongoing",
            "verificationState": "candidate",
        }),
        ("SRC_REUTERS_TEST", "Source", {
            "sourceName": "reuters.com", "sourceTier": 2,
        }),
        ("SRC_AP_TEST", "Source", {
            "sourceName": "apnews.com", "sourceTier": 2,
        }),
        ("ART_REUTERS_TEST", "NewsArticle", {
            "headline": "검증용 사건 보도 1",
            "articleUrl": "https://reuters.com/test-1",
            "evidenceQuote": "통항 제한이 발표됐다",
            "publishedBy": "SRC_REUTERS_TEST",
            "publishedAt": "2099-08-13T01:00:00",
            "reportsEvent": "EVT_LIVE_TEST",
        }),
        ("ART_AP_TEST", "NewsArticle", {
            "headline": "검증용 사건 보도 2",
            "articleUrl": "https://apnews.com/test-2",
            "evidenceQuote": "당국이 통항 제한을 확인했다",
            "publishedBy": "SRC_AP_TEST",
            "publishedAt": "2099-08-13T02:00:00",
            "reportsEvent": "EVT_LIVE_TEST",
        }),
    ])
    bo.materialize_subclass_types(graph)
    bo.materialize_property_chains(graph)

    states = verification.recompute(graph)
    state = graph.value(bo.PCTC.EVT_LIVE_TEST, bo.PCTC.verificationState)
    check("독립 2개 출처 사건 검증", state == Literal("verified"), str(states))

    public = production.verified_graph(graph)
    check("검증 사건은 질의 그래프에 유지",
          (bo.PCTC.EVT_LIVE_TEST, RDF.type, bo.PCTC.DisruptionEvent) in public)
    check("미검증 사건은 질의 그래프에서 제거",
          (bo.PCTC.EVT_UNVERIFIED_TEST, RDF.type,
           bo.PCTC.DisruptionEvent) not in public)

    events = verification.active_events(public, require_verified=True)
    check("검증 사건만 화면 노출", len(events) == 1, str(events))
    check("원문 URL 전달", events[0].get("articleUrl", "").startswith("https://"))
    check("독립 출처 수 전달", events[0].get("sourceCount") == "2")

    results = gates.run_all(graph)
    check("운영 게이트 통과", gates.all_passed(results),
          ", ".join(f"{item.gate}:{len(item.violations)}" for item in results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
