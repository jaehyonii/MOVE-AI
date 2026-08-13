"""
경로 앵커 — 모든 파일 경로를 이 패키지 위치에서 잡는다.

상대 경로(`data/articles`, `eval/*.jsonl`)를 그대로 두면 실행 디렉터리에
따라 다른 파일을 읽고 쓴다. CLI 로만 쓸 때는 "항상 저장소 루트에서 돈다"는
암묵적 전제가 있어 문제가 드러나지 않았지만, FastAPI·컨테이너에서는 작업
디렉터리를 우리가 정하지 않는다.

이 실패는 조용하다 — 미매칭 로그가 엉뚱한 곳에 새로 생기면 커버리지 지표는
0줄로 보이고, 로그가 곧 다음 할 일 목록인 이 프로젝트에서 그건 '확장할
개체가 없다'는 잘못된 이야기가 된다. 그래서 `__file__` 기준으로 고정한다.

`PCTC_DATA_DIR` / `PCTC_EVAL_DIR` / `PCTC_OUT_DIR` 로 덮어쓸 수 있다.
컨테이너에서 이 셋만 볼륨으로 빼면 이미지가 읽기전용이어도 로그가 남는다.
"""

from __future__ import annotations

import os
from pathlib import Path

# 이 파일이 있는 곳 = chatbot 패키지 루트.
ROOT = Path(__file__).resolve().parent

# 저장소 루트. `.env` 를 여기서도 찾는다(기존 배치 유지).
REPO_ROOT = ROOT.parent


def _dir(env_name: str, default: Path) -> Path:
    raw = os.environ.get(env_name, "").strip()
    return Path(raw).expanduser().resolve() if raw else default


DATA_DIR = _dir("PCTC_DATA_DIR", ROOT / "data")
EVAL_DIR = _dir("PCTC_EVAL_DIR", ROOT / "eval")
OUT_DIR = _dir("PCTC_OUT_DIR", ROOT / "out")

ARTICLE_DIR = DATA_DIR / "articles"
ONTOLOGY_TTL = ROOT / "pctc-ontology.ttl"
