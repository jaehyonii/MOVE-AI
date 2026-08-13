"""
출처 신뢰 등급 (sourceTier) 판정

ROADMAP 1.2: `sourceTier` 를 반드시 채운다. 상충 보도가 있을 때 1차 출처를
우선하는 규칙(E4)의 근거이기 때문이다.

**이건 LLM 이 판단하지 않는다.** 도메인 -> 등급은 사실 조회지 추론이 아니다.
LLM 에게 "이 매체가 믿을 만한가"를 묻는 순간 답이 매번 달라지고, 근거를
댈 수 없는 신뢰도 판정이 파이프라인 상류에 박히게 된다.

  1 = 1차 출처 (운하청·항만청·IMO 등 당사자 공지)
  2 = 주요 통신사
  3 = 그 외

미등록 도메인은 3으로 떨어진다. 등급을 올리려면 이 표에 한 줄 추가하는
명시적 행위가 필요하며, 그 편이 조용히 승격되는 것보다 안전하다.
"""

from __future__ import annotations

DEFAULT_TIER = 3

# 도메인 접미사 매칭. 서브도메인(news.example.com)도 걸리도록 endswith 로 본다.
TIER_1_DOMAINS = {
    "suezcanal.gov.eg",        # 수에즈운하청
    "mpa.gov.sg",              # 싱가포르 해사항만청
    "busanpa.com",             # 부산항만공사
    "imo.org",                 # 국제해사기구
    "pancanal.com",            # 파나마운하청
    "portofantwerpbruges.com",
    "bremenports.de",
    "mof.go.kr",               # 해양수산부
    "spc.gov.sg",
}

TIER_2_DOMAINS = {
    "reuters.com",
    "apnews.com",
    "bloomberg.com",
    "afp.com",
    "yna.co.kr",               # 연합뉴스
    "yonhapnews.co.kr",
    "ft.com",
    "wsj.com",
    "lloydslist.com",
    "tradewindsnews.com",
    "joc.com",
}


def tier_for(domain: str) -> int:
    """도메인의 신뢰 등급. 모르는 도메인은 DEFAULT_TIER."""
    d = (domain or "").strip().lower().removeprefix("www.")
    if not d:
        return DEFAULT_TIER
    for known in TIER_1_DOMAINS:
        if d == known or d.endswith("." + known):
            return 1
    for known in TIER_2_DOMAINS:
        if d == known or d.endswith("." + known):
            return 2
    return DEFAULT_TIER


def unknown_domains(articles: list[dict]) -> list[tuple[str, int]]:
    """
    등급 3으로 떨어진 도메인을 빈도순으로. 등급표의 다음 확장 대상 목록이다.

    검색어 커버리지 공백과 같은 성격의 지표다 — 표에 없다는 사실을
    드러내지 않으면 '전부 3등급'인 상태가 정상처럼 보인다.
    """
    counts: dict[str, int] = {}
    for a in articles:
        if a.get("sourceTier", DEFAULT_TIER) == DEFAULT_TIER:
            d = (a.get("domain") or "").lower()
            if d:
                counts[d] = counts.get(d, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
