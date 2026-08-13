"""
`.env` 로딩 — 환경변수를 읽기 전에 한 번 거치는 지점.

경로를 명시적으로 잡는 이유: python-dotenv 의 기본 탐색(`find_dotenv`)은
호출한 파일 위치에서 위로 거슬러 올라간다. 다른 디렉터리에서 실행하거나
패키지 안쪽에서 부르면 조용히 못 찾고 넘어가는데, 그 조용한 실패는
"키를 넣었는데 왜 폴백으로 떨어지지?" 로 나타나서 진단이 어렵다.
후보 두 곳(`chatbot/.env`, 저장소 루트 `.env`)으로 못 박는다.

`override=False` 인 이유: 셸이나 CI 에서 이미 주입한 값이 파일보다
우선이어야 한다. 파일이 실행 환경을 덮어쓰면, 배포 환경에서 개발용 키가
조용히 이기는 사고가 난다.
"""

from __future__ import annotations

import os
from pathlib import Path

import paths

ROOT = paths.ROOT

# 두 자리를 순서대로 본다: 패키지 안(컨테이너에 넣는 경우) -> 저장소 루트
# (기존 배치). 탐색을 재귀로 만들지 않는 이유는 파일 상단 설명 그대로다 —
# 후보를 두 개로 못 박아야 "어느 파일을 읽었는가"가 항상 확정된다.
ENV_CANDIDATES = [paths.ROOT / ".env", paths.REPO_ROOT / ".env"]


def env_file() -> Path:
    """실제로 읽을 `.env`. 없으면 첫 후보를 그대로 돌려준다(에러 메시지용)."""
    for candidate in ENV_CANDIDATES:
        if candidate.exists():
            return candidate
    return ENV_CANDIDATES[0]


ENV_FILE = env_file()

_loaded = False


def load_env(*, force: bool = False) -> bool:
    """
    `.env` 를 프로세스에 1회 반영한다. 실제로 파일을 읽었으면 True.

    dotenv 패키지가 없는데 `.env` 가 존재하면 예외를 올린다. 여기서
    조용히 넘어가면 사용자는 키를 파일에 적어두고도 계속 폴백을 보게 되고,
    원인이 "패키지 미설치"라는 걸 알아낼 단서가 아무 데도 남지 않는다.
    파일이 아예 없으면 로드할 게 없으므로 그냥 넘어간다 — 환경변수를
    직접 설정하는 방식도 여전히 유효한 사용법이다.
    """
    global _loaded
    if _loaded and not force:
        return False
    _loaded = True

    target = env_file()
    if not target.exists():
        return False

    try:
        from dotenv import load_dotenv
    except ImportError as e:
        raise RuntimeError(
            f"{target} 가 있는데 python-dotenv 가 없어 읽지 못한다: "
            f"pip install python-dotenv") from e

    return load_dotenv(target, override=False)


def env(name: str, default: str | None = None) -> str | None:
    """`.env` 를 반영한 뒤 환경변수를 읽는다."""
    load_env()
    value = os.environ.get(name)
    return value if value else default
