"""데모 그래프와 실뉴스 운영 그래프를 분리한다."""

from __future__ import annotations

import os

from rdflib import Graph, Literal, RDF

import build_ontology as bo
from scenarios import fake_events, glovis_fleet


def data_mode() -> str:
    mode = os.environ.get("PCTC_DATA_MODE", "demo").strip().lower()
    if mode not in {"demo", "production"}:
        raise ValueError("PCTC_DATA_MODE 는 demo 또는 production 이어야 한다")
    return mode


def _remove_nodes(g: Graph, nodes: set) -> None:
    for node in nodes:
        g.remove((node, None, None))
        g.remove((None, None, node))


def reference_graph() -> Graph:
    """스키마·지리·계약·데모 운항망은 유지하고 합성 사건만 제거한다.

    실제 운항 데이터 연동 전까지 항차·화물은 합성 데이터다. 다만 뉴스 사건과
    기사만큼은 운영 모드에서 절대 데모 픽스처가 섞이지 않도록 여기서 분리한다.
    """
    g = bo.build()
    events = set(g.subjects(RDF.type, bo.PCTC.DisruptionEvent))
    articles = set(g.subjects(RDF.type, bo.PCTC.NewsArticle))
    sources = set(g.subjects(RDF.type, bo.PCTC.Source))
    clusters = set(g.subjects(RDF.type, bo.PCTC.CrisisCluster))
    _remove_nodes(g, events | articles | sources | clusters)
    return glovis_fleet.apply_to(g)


def verified_graph(source: Graph) -> Graph:
    """API가 읽을 수 있도록 미검증 사건과 그 기사 근거를 제거한 사본."""
    graph = Graph()
    bo._bind(graph)
    for triple in source:
        graph.add(triple)

    unverified = {
        event for event in graph.subjects(RDF.type, bo.PCTC.DisruptionEvent)
        if (event, bo.PCTC.verificationState, Literal("verified")) not in graph
    }
    hidden_articles = {
        article for event in unverified
        for article in graph.subjects(bo.PCTC.reportsEvent, event)
    }
    _remove_nodes(graph, unverified | hidden_articles)
    return graph


def demo_graph() -> Graph:
    base = bo.build()
    with_fleet = glovis_fleet.apply_to(base)
    return fake_events.apply_to(with_fleet).graph
