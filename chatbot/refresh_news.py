"""실뉴스를 수집해 검증된 운영 온톨로지를 갱신하는 Cloud Run Job 엔트리포인트.

    python refresh_news.py --timespan 1d --limit 50 --fetch-body

흐름은 고정이다.
  GDELT 수집 -> 본문 보강 -> LLM/규칙 추출 -> E1/E2 승격 -> 출처 검증
  -> 수명주기 갱신 -> 전체 게이트 -> production.ttl/GCS 게시
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from collector import content, gdelt, search_terms, store
from extractor import extract as extractor
from extractor import promote as promoter
from gates import validate as gates

import graphstore
import production
import verification


def main() -> int:
    parser = argparse.ArgumentParser(description="PCTC 실뉴스 운영 그래프 갱신")
    parser.add_argument("--timespan", default="1d")
    parser.add_argument("--limit", type=int, default=50,
                        help="GDELT 배치당 최대 기사 수")
    parser.add_argument("--max-batches", type=int,
                        help="가중치가 높은 검색어 배치 N개만 실행")
    parser.add_argument("--fetch-body", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--dry-run", action="store_true",
                        help="게시하지 않고 결과와 게이트만 확인")
    args = parser.parse_args()

    graph = graphstore.load() or production.reference_graph()
    terms = search_terms.derive(graph)
    batches = gdelt.build_batches(terms)
    if args.max_batches:
        batches = batches[:args.max_batches]
        terms = [term for batch in batches for term in batch]
    print(f"운영 그래프 {len(graph)} 트리플 / 검색어 {len(terms)}개 / "
          f"배치 {len(batches)}개")

    articles, collect_errors = gdelt.collect(
        terms, timespan=args.timespan, max_records=args.limit)
    if collect_errors:
        print(f"수집 부분 실패 {len(collect_errors)}건", file=sys.stderr)
        for error in collect_errors[:5]:
            print(f"  {error}", file=sys.stderr)

    if args.fetch_body and articles:
        body_errors = content.enrich(articles)
        print(f"본문 보강 {sum(bool(item.body) for item in articles)}/{len(articles)}건")
        if body_errors:
            print(f"본문 보강 실패 {len(body_errors)}건", file=sys.stderr)

    if articles:
        new_count, duplicate_count = store.save(articles)
        archive = graphstore.archive_articles([item.to_dict() for item in articles])
        print(f"기사 {len(articles)}건 / 로컬 신규 {new_count} / 중복 {duplicate_count}")
        if archive:
            print(f"원문 메타데이터 보관: {archive}")

        extracted_articles = [extractor.Article.from_dict(item.to_dict()) for item in articles]
        pairs = extractor.extract_many(
            graph, extracted_articles, use_llm=not args.no_llm, verbose=False)
        promotions = promoter.promote_many(graph, pairs)
        merged = promoter.apply_promotions(graph, promotions)
        rejected = Counter(item.rejected.split(":")[0]
                           for item in promotions if item.rejected)
        print(f"승격 신규 {sum(item.ok and not item.duplicate for item in promotions)} / "
              f"중복 흡수 {sum(item.ok and item.duplicate for item in promotions)} / "
              f"기각 {sum(bool(item.rejected) for item in promotions)}")
        if rejected:
            print(f"기각 사유: {dict(rejected)}")
    else:
        merged = graph
        print("신규 기사가 없어 기존 운영 그래프의 수명주기만 갱신한다.")

    states = verification.recompute(merged)
    resolved = verification.refresh_lifecycle(merged)
    print(f"출처 검증 {states} / 종료 처리 {resolved}건")

    results = gates.run_all(merged)
    for result in results:
        mark = "PASS" if result.passed else f"FAIL ({len(result.violations)}건)"
        print(f"{result.gate} {result.description}: {mark}")
        for violation in result.violations[:5]:
            print(f"  {violation}")
    if not gates.all_passed(results):
        print("게이트 실패로 운영 그래프를 게시하지 않는다.", file=sys.stderr)
        return 1

    if args.dry_run:
        print("--dry-run: 운영 그래프를 게시하지 않았다.")
        return 0

    destination = graphstore.save(merged)
    visible = verification.active_events(merged, require_verified=True)
    print(f"게시 완료: {destination} / 화면 노출 사건 {len(visible)}건")
    return 0


if __name__ == "__main__":
    sys.exit(main())
