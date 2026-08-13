"""
추출 래퍼 — 저장된 기사 레코드를 ExtractionResult 로 바꾼다.

얇게 유지한다. 스키마는 `llm/extraction.py`, 호출은 `llm/client.py`,
그래프 승격은 `extractor/promote.py` 가 맡는다. 여기 있는 건 셋을 잇는
배선과 폴백 판단뿐이다.

폴백은 `router/dispatch.decide()` 와 같은 규칙을 따른다. 조용히 내려가지
않고 이유를 `fallback_reason` 에 실어 올린다 — 설정 오류로 전 기사가
규칙 기반으로 처리되는데 지표는 'LLM 추출'이라고 표시되는 상황을 막는다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from rdflib import Graph

import paths
from llm import client as llm_client
from llm.models import ExtractionResult

STORE_DIR = paths.ARTICLE_DIR


@dataclass
class Article:
    """저장소 레코드. collector/gdelt.Article 의 직렬화 형태를 그대로 받는다."""
    url: str
    title: str
    domain: str
    seendate: str = ""
    sourceTier: int = 3
    matched_terms: list[str] | None = None
    body: str = ""              # 지금은 항상 비어 있다 — 아래 주석 참조

    @classmethod
    def from_dict(cls, d: dict) -> "Article":
        return cls(
            url=d.get("url", ""), title=d.get("title", ""),
            domain=d.get("domain", ""), seendate=d.get("seendate", ""),
            sourceTier=int(d.get("sourceTier", 3)),
            matched_terms=d.get("matched_terms") or [],
            body=d.get("body", ""),
        )

    def as_prompt(self) -> str:
        """
        추출기에 넘길 텍스트.

        `matched_terms`(어느 검색어로 걸렸는지)는 **일부러 넣지 않는다.**
        검색어에 '수에즈'가 있다는 사실을 알려주면 모델이 기사에 없는
        개체를 답으로 적어 넣는다. 그러면 관련성 판정과 표기 추출이 둘 다
        검색어의 메아리가 되어, 정밀도를 측정할 수 없게 된다.

        본문(body)은 현재 항상 비어 있다. GDELT artlist 응답이 제목까지만
        주기 때문이다. 필드를 미리 열어둔 이유는 본문 수집이 붙어도
        스키마와 프롬프트를 고치지 않게 하기 위해서다.
        """
        lines = [f"[출처] {self.domain} (신뢰등급 {self.sourceTier})"]
        if self.seendate:
            lines.append(f"[게재] {self.seendate}")
        lines.append(f"[제목] {self.title}")
        if self.body:
            lines.append(f"[본문]\n{self.body}")
        else:
            lines.append("[본문] 없음 — 제목만으로 판단할 것. "
                         "제목에 없는 사실을 채우지 말 것.")
        return "\n".join(lines)


def load_articles(date: str | None = None,
                  store_dir: Path = STORE_DIR) -> list[Article]:
    """저장소에서 기사를 읽는다. date 가 없으면 전체 일자를 합친다."""
    if not store_dir.exists():
        return []
    paths = ([store_dir / f"{date}.jsonl"] if date
             else sorted(store_dir.glob("*.jsonl")))
    out: list[Article] = []
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(Article.from_dict(json.loads(line)))
    return out


def extract_one(g: Graph, article: Article, *, use_llm: bool = True,
                model: str = llm_client.DEFAULT_MODEL) -> ExtractionResult:
    """기사 하나를 추출한다. LLM 이 안 되면 규칙 기반으로 내려간다."""
    from extractor import keyword

    reason = ""
    if use_llm:
        if not llm_client.available():
            reason = "자격증명 또는 SDK 없음"
        else:
            try:
                return llm_client.extract(article.as_prompt(), g, model=model)
            except (llm_client.LLMUnavailable,
                    llm_client.LLMProtocolError) as e:
                reason = f"{type(e).__name__}: {e}"
            except Exception as e:
                # Pydantic 검증 실패도 여기로 온다. 스키마를 어긴 출력은
                # 버리는 게 맞지만, 이유는 남겨야 프롬프트를 고칠 수 있다.
                reason = f"출력 검증 실패: {e}"

    result = keyword.extract(g, article.as_prompt(),
                             source_tier=article.sourceTier)
    # 규칙 기반 추출기가 자체적으로 남긴 사유가 있으면 덮어쓰지 않는다.
    if reason:
        result.fallback_reason = reason
    return result


def extract_many(g: Graph, articles: list[Article], *, use_llm: bool = True,
                 model: str = llm_client.DEFAULT_MODEL,
                 verbose: bool = True) -> list[tuple[Article, ExtractionResult]]:
    """기사 여러 건. 한 건이 실패해도 나머지를 계속 처리한다."""
    out = []
    for i, article in enumerate(articles, 1):
        result = extract_one(g, article, use_llm=use_llm, model=model)
        if verbose:
            mark = "O" if result.is_relevant else "."
            print(f"  [{i}/{len(articles)}] {mark} {article.title[:66]}")
        out.append((article, result))
    return out
