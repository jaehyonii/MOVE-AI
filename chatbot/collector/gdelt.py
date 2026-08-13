"""
GDELT 2.0 DOC API 수집기

무료, 키 불필요, 15분 단위 갱신. 글로벌 커버리지가 넓은 대신 노이즈가 많다
(ROADMAP 1.2). 여기서는 노이즈를 거르지 않는다 — 관련성 판정은 하류의
LLM 추출(`isRelevant`)이 할 일이고, 수집기가 미리 걸러내면 그 판정의
재현율을 측정할 방법이 없어진다.

의존성을 늘리지 않으려고 stdlib `urllib` 만 쓴다. 수집기는 요청 몇 개를
순차로 던지는 게 전부라 requests/httpx 를 끌어올 이유가 없다.

주의: GDELT 는 잘못된 질의에도 HTTP 200 에 HTML 오류 페이지를 돌려준다.
상태 코드만 보고 성공으로 처리하면 조용히 0건이 쌓인다.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from collector.search_terms import SearchTerm
from collector.sources import tier_for

API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
USER_AGENT = "pctc-disruption-diagnosis/0.1 (research prototype)"

# GDELT 질의 길이 제한이 명시돼 있지 않아 보수적으로 잡는다. 한 배치가
# 너무 커지면 오류 페이지가 오고, 그건 위 주석의 조용한 0건으로 이어진다.
MAX_TERMS_PER_QUERY = 6
MAX_QUERY_CHARS = 350


class GdeltError(RuntimeError):
    """수집 실패. 호출부가 부분 실패를 이어갈 수 있게 배치 단위로 올린다."""


@dataclass
class Article:
    url: str
    title: str
    domain: str
    language: str
    seendate: str
    sourceTier: int
    matched_terms: list[str]
    body: str = ""

    def to_dict(self) -> dict:
        return {
            "url": self.url, "title": self.title, "domain": self.domain,
            "language": self.language, "seendate": self.seendate,
            "sourceTier": self.sourceTier, "matched_terms": self.matched_terms,
            "body": self.body,
            "collector": "gdelt",
        }


def _quote_term(term: str) -> str:
    """공백이 있는 표기는 구문 검색으로 묶는다. 안 묶으면 토큰 OR 이 된다."""
    return f'"{term}"' if " " in term.strip() else term.strip()


def build_batches(terms: list[SearchTerm]) -> list[list[SearchTerm]]:
    """검색어를 질의 배치로 나눈다. 가중치 순서를 유지한다."""
    batches: list[list[SearchTerm]] = []
    current: list[SearchTerm] = []
    length = 0
    for t in terms:
        piece = len(_quote_term(t.term)) + 4      # " OR " 만큼
        if current and (len(current) >= MAX_TERMS_PER_QUERY
                        or length + piece > MAX_QUERY_CHARS):
            batches.append(current)
            current, length = [], 0
        current.append(t)
        length += piece
    if current:
        batches.append(current)
    return batches


def _fetch(query: str, timespan: str, max_records: int,
           retries: int = 4, backoff: float = 12.0,
           timeout: float = 60.0) -> list[dict]:
    """
    질의 1건. 429 와 타임아웃은 지수 백오프로 재시도한다.

    이 재시도는 성능 최적화가 아니라 **동작 요건**이다. GDELT 는 IP 단위로
    강하게 조이며(측정: 15초 간격에서도 4회 중 2회 429), 재시도가 없으면
    수집기가 빈손으로 끝난다. 유료 티어라는 탈출구도 없다.

    타임아웃을 넉넉히 두는 이유: 관련도 정렬은 매칭 집합 전체를 훑으므로
    최신순보다 느리다. 그리고 타임아웃은 반드시 여기서 잡아야 한다 —
    배치 하나가 늦다고 수집 전체가 죽으면 부분 성공이라는 설계가 무의미해진다.
    """
    params = {
        "query": query,
        "mode": "artlist",
        "format": "json",
        "maxrecords": str(max_records),
        "timespan": timespan,
        # 정렬을 지정하지 않는다 = GDELT 기본값인 관련도 순.
        #
        # `sort=datedesc` 를 쓰면 안 된다. 검색어 OR 배치는 매칭 집합이
        # 거대해서, 최신순 정렬은 "가장 최근에 발행된 아무 기사"를 준다.
        # 측정 결과 datedesc 는 8건 전부 무관(게임 다운로드 페이지 등),
        # 관련도 정렬은 8건 대부분이 해운 교란 보도였다. 최신성은
        # `timespan` 으로 이미 제한하고 있으므로 정렬까지 최신순일 이유가 없다.
    }
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"

    last = ""
    for attempt in range(retries):
        request = urllib.request.Request(url,
                                         headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise GdeltError(f"HTTP {e.code}: {e.reason}") from e
            last = "HTTP 429 (속도 제한)"
            if attempt < retries - 1:
                time.sleep(backoff * (2 ** attempt))
            continue
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            # 읽기 타임아웃은 URLError 를 거치지 않고 raw TimeoutError 로
            # 올라온다. OSError 까지 받는 이유는 연결 재설정 등도 재시도
            # 대상이기 때문이다. 여기서 놓치면 배치 하나가 전체를 죽인다.
            last = f"{type(e).__name__}: {e}"
            if attempt < retries - 1:
                time.sleep(backoff * (2 ** attempt))
            continue

        if not raw.strip():
            return []                              # 결과 없음은 빈 본문이다
        try:
            return json.loads(raw).get("articles", [])
        except json.JSONDecodeError as e:
            # HTTP 200 + HTML 오류 페이지. 잡지 않으면 0건으로 위장된다.
            raise GdeltError(f"JSON 이 아닌 응답: {raw[:200]!r}") from e

    raise GdeltError(f"{retries}회 재시도 후에도 실패: {last}")


def collect(terms: list[SearchTerm], *, timespan: str = "1d",
            max_records: int = 75, pause: float = 12.0,
            verbose: bool = True) -> tuple[list[Article], list[str]]:
    """
    검색어로 기사를 수집한다. (기사 목록, 배치 오류 목록) 을 돌려준다.

    한 배치가 실패해도 전체를 중단하지 않는다. 수집은 부분 성공이 정상이며,
    실패한 배치를 삼키지 않고 반환값으로 올려 호출부가 기록하게 한다.

    같은 기사가 여러 배치에 걸리면 `matched_terms` 를 합친다. 어느 검색어로
    걸렸는지는 나중에 '이 사건이 왜 수집됐는가'를 되짚는 단서가 된다.
    """
    found: dict[str, Article] = {}
    errors: list[str] = []
    batches = build_batches(terms)

    for i, batch in enumerate(batches, 1):
        query = " OR ".join(_quote_term(t.term) for t in batch)
        if len(batch) > 1:
            query = f"({query})"
        if verbose:
            print(f"  [{i}/{len(batches)}] {query[:80]}")
        try:
            rows = _fetch(query, timespan, max_records)
        except GdeltError as e:
            errors.append(f"배치 {i} ({query[:60]}): {e}")
            continue

        names = [t.term for t in batch]
        for row in rows:
            url = (row.get("url") or "").strip()
            if not url:
                continue
            domain = (row.get("domain") or "").lower()
            existing = found.get(url)
            if existing:
                existing.matched_terms = sorted(
                    set(existing.matched_terms) | set(names))
                continue
            found[url] = Article(
                url=url,
                title=(row.get("title") or "").strip(),
                domain=domain,
                language=row.get("language") or "",
                seendate=row.get("seendate") or "",
                sourceTier=tier_for(domain),
                matched_terms=sorted(names),
            )
        if pause and i < len(batches):
            time.sleep(pause)          # 배치 간 간격. 위 _fetch 주석 참조

    return list(found.values()), errors
