"""검증된 운영 그래프의 로컬/GCS 저장과 API 측 주기적 갱신."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from rdflib import Graph

import paths
import production
import build_ontology as bo


GRAPH_OBJECT = os.environ.get("PCTC_GRAPH_OBJECT", "graphs/production.ttl")
LOCAL_GRAPH = Path(os.environ.get(
    "PCTC_PRODUCTION_TTL", str(paths.OUT_DIR / "production.ttl")))


def _bucket_name() -> str:
    return os.environ.get("PCTC_GRAPH_BUCKET", "").strip()


def describe() -> str:
    bucket = _bucket_name()
    return f"gs://{bucket}/{GRAPH_OBJECT}" if bucket else str(LOCAL_GRAPH)


def _gcs_blob():
    from google.cloud import storage

    client = storage.Client()
    return client.bucket(_bucket_name()).blob(GRAPH_OBJECT)


def version() -> str:
    bucket = _bucket_name()
    if bucket:
        from google.api_core.exceptions import NotFound

        blob = _gcs_blob()
        try:
            blob.reload()
        except NotFound:
            return "missing"
        return str(blob.generation or blob.updated or "unknown")
    if not LOCAL_GRAPH.exists():
        return "missing"
    return str(LOCAL_GRAPH.stat().st_mtime_ns)


def load() -> Graph | None:
    bucket = _bucket_name()
    if bucket:
        from google.api_core.exceptions import NotFound

        try:
            raw = _gcs_blob().download_as_bytes()
        except NotFound:
            return None
        graph = Graph()
        bo._bind(graph)
        graph.parse(data=raw.decode("utf-8"), format="turtle")
        return graph
    if not LOCAL_GRAPH.exists():
        return None
    graph = Graph()
    bo._bind(graph)
    graph.parse(str(LOCAL_GRAPH), format="turtle")
    return graph


def save(graph: Graph) -> str:
    payload = graph.serialize(format="turtle")
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8")

    LOCAL_GRAPH.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_GRAPH.write_text(payload, encoding="utf-8")

    bucket = _bucket_name()
    if bucket:
        blob = _gcs_blob()
        blob.upload_from_string(payload, content_type="text/turtle; charset=utf-8")
    return describe()


def archive_articles(records: list[dict]) -> str | None:
    """운영 갱신에 사용한 원문 메타데이터를 GCS에 실행 단위로 보관한다."""
    bucket = _bucket_name()
    if not bucket or not records:
        return None
    from google.cloud import storage

    stamp = datetime.now(timezone.utc).strftime("%Y/%m/%d/%H%M%S")
    name = f"articles/{stamp}.jsonl"
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)
    storage.Client().bucket(bucket).blob(name).upload_from_string(
        payload, content_type="application/x-ndjson; charset=utf-8")
    return f"gs://{bucket}/{name}"


class GraphCache:
    """읽기 요청을 막지 않고 새 그래프가 올라왔을 때 원자적으로 교체한다."""

    def __init__(self) -> None:
        self.mode = production.data_mode()
        self.refresh_seconds = max(15, int(os.environ.get(
            "PCTC_GRAPH_REFRESH_SECONDS", "300")))
        self.graph: Graph | None = None
        self.graph_version = ""
        self.last_checked = 0.0
        self.last_error = ""
        self._lock = threading.Lock()

    def get(self, *, force: bool = False) -> Graph:
        if self.mode == "demo":
            if self.graph is None:
                self.graph = production.demo_graph()
                self.graph_version = "demo-fixtures"
            return self.graph

        now = time.monotonic()
        if (not force and self.graph is not None
                and now - self.last_checked < self.refresh_seconds):
            return self.graph

        with self._lock:
            now = time.monotonic()
            if (not force and self.graph is not None
                    and now - self.last_checked < self.refresh_seconds):
                return self.graph
            self.last_checked = now
            try:
                remote_version = version()
                if self.graph is None or remote_version != self.graph_version:
                    loaded = load()
                    self.graph = production.verified_graph(
                        loaded) if loaded is not None else production.reference_graph()
                    self.graph_version = remote_version
                self.last_error = ""
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                if self.graph is None:
                    raise
            return self.graph
