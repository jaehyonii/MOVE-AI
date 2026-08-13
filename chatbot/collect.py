"""
뉴스 수집 실행기 (ROADMAP 1번)

    python collect.py --dry-run          # 검색어만 확인, 네트워크 안 씀
    python collect.py                    # GDELT 에서 최근 1일치 수집
    python collect.py --timespan 3d --limit 20
    python collect.py --stats            # 저장소 현황

검색어는 코드가 아니라 그래프에서 나온다(ROADMAP 1.1). 온톨로지가 커지면
수집 범위가 저절로 넓어지고, 표기가 빈약한 개체는 `--dry-run` 의 커버리지
공백에 드러난다.

여기서 관련성을 판정하지 않는다. 노이즈 제거는 하류 LLM 추출의
`isRelevant` 가 맡으며, 수집기가 미리 걸러내면 그 판정의 재현율을 측정할
수 없게 된다.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from collector import content, gdelt, sources, store
from collector import search_terms as terms_module
import production


def build_graph():
    """실뉴스 검색어를 만들기 위한 운영 기준 그래프를 반환한다."""
    return production.reference_graph()


def show_terms(terms, limit: int | None = None) -> None:
    shown = terms if limit is None else terms[:limit]
    for t in shown:
        print(f"  {t.weight:>4}  {t.source:<11} {t.origin:<22} {t.term}")
    if limit is not None and len(terms) > limit:
        print(f"  ... 외 {len(terms) - limit}개")


def cmd_stats() -> int:
    records = store.load_all()
    if not records:
        print("저장된 기사가 없다. `python collect.py` 로 수집한다.")
        return 0
    print(f"저장 기사 {len(records)}건")

    tiers = Counter(r.get("sourceTier", 3) for r in records.values())
    print("\n출처 등급 분포")
    for tier in sorted(tiers):
        label = {1: "1차 출처", 2: "주요 통신사"}.get(tier, "그 외")
        print(f"  등급 {tier} ({label}): {tiers[tier]}건")

    langs = Counter(r.get("language") or "?" for r in records.values())
    print("\n언어 상위")
    for lang, n in langs.most_common(5):
        print(f"  {lang}: {n}건")

    unknown = sources.unknown_domains(list(records.values()))
    if unknown:
        print(f"\n미등록 도메인 상위 (등급표 확장 대상, 총 {len(unknown)}개)")
        for domain, n in unknown[:10]:
            print(f"  {n:>4}건  {domain}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="PCTC 뉴스 수집")
    ap.add_argument("--dry-run", action="store_true",
                    help="검색어와 질의 배치만 출력. 네트워크를 쓰지 않는다")
    ap.add_argument("--stats", action="store_true", help="저장소 현황만 출력")
    ap.add_argument("--timespan", default="1d", help="GDELT 조회 기간 (예: 1d, 3d)")
    ap.add_argument("--limit", type=int, default=75,
                    help="배치당 최대 기사 수 (GDELT 상한 250)")
    ap.add_argument("--max-batches", type=int,
                    help="상위 N개 배치만 수집 (가중치 높은 쪽부터)")
    ap.add_argument("--fetch-body", action="store_true",
                    help="원문 페이지에서 메타 설명과 본문 문단을 보강")
    args = ap.parse_args()

    if args.stats:
        return cmd_stats()

    g = build_graph()
    terms = terms_module.derive(g)
    print(f"그래프 {len(g)} 트리플 -> 검색어 {len(terms)}개\n")

    gaps = terms_module.coverage_gaps(g)
    if gaps:
        print("검색어를 못 내놓는 개체 (수집 사각지대):")
        for name, cls in gaps:
            print(f"  {name} ({cls})")
        print()

    batches = gdelt.build_batches(terms)
    if args.max_batches:
        batches = batches[:args.max_batches]
        terms = [t for b in batches for t in b]

    if args.dry_run:
        print("검색어 (가중치 내림차순)")
        show_terms(terms)
        print(f"\n질의 배치 {len(batches)}개")
        for i, batch in enumerate(batches, 1):
            query = " OR ".join(gdelt._quote_term(t.term) for t in batch)
            print(f"  [{i}] ({query})" if len(batch) > 1 else f"  [{i}] {query}")
        print("\n--dry-run 이므로 네트워크 요청은 하지 않았다.")
        return 0

    print(f"GDELT 수집 (기간 {args.timespan}, 배치 {len(batches)}개)")
    articles, errors = gdelt.collect(
        terms, timespan=args.timespan, max_records=args.limit)

    if errors:
        print(f"\n실패한 배치 {len(errors)}개:", file=sys.stderr)
        for e in errors:
            print(f"  {e}", file=sys.stderr)

    if not articles:
        print("\n수집된 기사가 없다.")
        return 1 if errors else 0

    if args.fetch_body:
        body_errors = content.enrich(articles)
        with_body = sum(bool(a.body) for a in articles)
        print(f"\n본문 보강 {with_body}/{len(articles)}건")
        if body_errors:
            print(f"본문을 읽지 못한 기사 {len(body_errors)}건", file=sys.stderr)

    new, dup = store.save(articles)
    print(f"\n수집 {len(articles)}건 -> 신규 {new}건 / 기존 중복 {dup}건")

    tiers = Counter(a.sourceTier for a in articles)
    print("출처 등급: " + ", ".join(
        f"{t}등급 {tiers[t]}건" for t in sorted(tiers)))

    print("\n표제 미리보기")
    for a in sorted(articles, key=lambda x: (x.sourceTier, x.domain))[:8]:
        print(f"  [{a.sourceTier}] {a.domain:<24} {a.title[:60]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
