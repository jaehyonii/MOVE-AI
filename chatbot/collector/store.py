"""
일별 기사 저장소

형식은 jsonl 이다. 기사 하나가 한 줄이라 append 로 누적되고, 중간에
깨져도 그 줄만 잃는다. DB 를 쓰지 않는 이유: 지금 필요한 건 '추출 단계에
먹일 원문 더미'이지 질의 대상이 아니다. 질의는 온톨로지가 한다.

URL 기준으로 중복을 제거한다. 같은 기사가 여러 날 수집되면 첫 수집일 파일에만
남고, 재수집분은 `matched_terms` 만 합친다 — 같은 기사가 다른 검색어로도
걸렸다는 사실 자체가 커버리지 정보다.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import paths
from collector.gdelt import Article

STORE_DIR = paths.ARTICLE_DIR


def path_for(day: date, base: Path = STORE_DIR) -> Path:
    return base / f"{day.isoformat()}.jsonl"


def load_all(base: Path = STORE_DIR) -> dict[str, dict]:
    """저장소 전체를 URL -> 기사 dict 로 읽는다."""
    out: dict[str, dict] = {}
    if not base.exists():
        return out
    for file in sorted(base.glob("*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue           # 깨진 줄 하나가 저장소 전체를 막지 않는다
            if record.get("url"):
                out[record["url"]] = record
    return out


def save(articles: list[Article], day: date | None = None,
         base: Path = STORE_DIR) -> tuple[int, int]:
    """
    새 기사만 저장한다. (신규 저장 수, 중복 건너뛴 수) 를 돌려준다.

    중복이 몇 건인지 세는 이유: 수집이 매번 같은 것만 긁어오고 있는지
    (= 검색어가 정체됐는지) 드러나는 신호이기 때문이다.
    """
    day = day or date.today()
    known = load_all(base)
    target = path_for(day, base)
    target.parent.mkdir(parents=True, exist_ok=True)

    new, dup = [], 0
    for article in articles:
        if article.url in known:
            dup += 1
            continue
        new.append(article)
        known[article.url] = article.to_dict()

    if new:
        with target.open("a", encoding="utf-8") as f:
            for article in new:
                f.write(json.dumps(article.to_dict(), ensure_ascii=False) + "\n")
    return len(new), dup
