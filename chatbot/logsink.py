"""
커버리지 로그 sink — 로컬 파일 또는 GCS

이 로그들(`unmatched_alias`, `unsupported_questions`, `rejected_events`)은
부수적인 디버그 출력이 아니라 **다음에 무엇을 만들지 정하는 근거**다. 실제로
이 로그가 온톨로지 확장을 두 번 이끌었다(부산항 파업 축약형 → `hasAlias`
domain 제거 / 홍해·호르무즈 → `containsChokepoint` 신설).

Cloud Run 에서 그냥 파일로 쓰면 이 근거가 사라진다. 컨테이너 파일시스템은
인메모리이고 인스턴스가 재활용되면 없어지며, 인스턴스가 여러 개면 각자 따로
쓴다. 그런데 **에러는 나지 않는다** — 커버리지 지표가 조용히 0줄이 되고,
'확장할 개체가 없다'는 잘못된 이야기를 하게 된다.

## GCS 에 어떻게 쌓는가

`PCTC_LOG_BUCKET` 이 설정되면 레코드 하나를 객체 하나로 쓴다.

    gs://<bucket>/<prefix>/<로그이름>/<날짜>/<타임스탬프>-<난수>.json

GCS 객체는 이어붙일 수 없다. 한 객체를 읽어서 다시 쓰는 방식은 인스턴스가
둘 이상이면 서로의 줄을 덮어쓴다 — 그리고 그 손실 역시 조용하다. 레코드당
객체 하나면 동시 쓰기가 서로를 건드리지 않고, 이름이 시각순이라 나중에
이어붙이면 원래 jsonl 과 같은 것이 된다(`python chatbot/logs.py`).

## 쓰기가 실패하면 예외를 올린다

답변 하나를 잃더라도 그게 낫다. 권한 설정이 틀렸을 때 삼키면 미매칭이
날 때마다 조용히 유실되어 커버리지가 0으로 보이는데, 그건 이 파일이 막으려는
바로 그 실패다. 예외를 올리면 첫 요청에서 바로 드러난다.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paths

BUCKET_ENV = "PCTC_LOG_BUCKET"
PREFIX_ENV = "PCTC_LOG_PREFIX"
DEFAULT_PREFIX = "eval"

_client = None


def bucket_name() -> str:
    """설정된 GCS 버킷. 비어 있으면 로컬 파일 모드다."""
    return os.environ.get(BUCKET_ENV, "").strip()


def prefix() -> str:
    return os.environ.get(PREFIX_ENV, "").strip() or DEFAULT_PREFIX


def describe() -> str:
    """어디에 쌓이고 있는지. `/health` 가 이걸 노출한다."""
    name = bucket_name()
    if name:
        return f"gs://{name}/{prefix()}"
    return str(paths.EVAL_DIR)


def _gcs_bucket():
    # 지연 임포트. 로컬 실행에 google-cloud-storage 를 요구하지 않는다.
    global _client
    if _client is None:
        from google.cloud import storage
        _client = storage.Client()
    return _client.bucket(bucket_name())


def append(path: Path, record: dict) -> None:
    """
    레코드 한 건을 로그에 더한다.

    `path` 는 로컬 모드의 파일 경로이자 GCS 모드의 로그 이름(`path.stem`)이다.
    호출부가 지금까지 넘기던 것을 그대로 받아 sink 만 갈아끼우기 위한 것이다 —
    로그 이름을 새로 정의하면 기존 파일과 새 객체가 다른 이름을 갖게 된다.
    """
    line = json.dumps(record, ensure_ascii=False)

    name = bucket_name()
    if not name:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        return

    now = datetime.now(timezone.utc)
    blob_name = (f"{prefix()}/{path.stem}/{now:%Y-%m-%d}/"
                 f"{now:%Y%m%dT%H%M%S%f}-{uuid.uuid4().hex[:8]}.json")
    _gcs_bucket().blob(blob_name).upload_from_string(
        line, content_type="application/json")


def read_all(path: Path) -> list[dict]:
    """
    로그 전체를 시각순으로 읽는다.

    GCS 모드에서는 객체 이름이 곧 시각이라 이름순 정렬이 시각순이다.
    """
    name = bucket_name()
    if not name:
        if not path.exists():
            return []
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    blobs = sorted(_gcs_bucket().list_blobs(prefix=f"{prefix()}/{path.stem}/"),
                   key=lambda b: b.name)
    return [json.loads(b.download_as_text()) for b in blobs]
