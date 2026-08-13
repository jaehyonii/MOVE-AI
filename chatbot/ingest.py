"""
기사 -> 사건 인스턴스 적재 실행기 (ROADMAP 구현순서 2번)

    python ingest.py                      # 저장된 기사 전체를 규칙/LLM 으로 추출
    python ingest.py --date 2026-08-12    # 특정 일자만
    python ingest.py --no-llm             # 규칙 기반만 (하한선 측정)
    python ingest.py --limit 5 --verbose  # 소량 확인
    python ingest.py --out out/ingested.ttl

파이프라인은 고정이다.

    저장된 기사 -> [추출] -> [E1 매핑] -> [E2 정합] -> [중복 억제] -> 그래프
                                                                    -> [게이트 재검사]

`--out` 없이 돌리면 그래프를 저장하지 않는다. 기본을 드라이런으로 둔 이유는
추출 품질이 확인되기 전에 사건 인스턴스가 쌓이면, 나중에 어느 사건이 어느
추출기에서 왔는지 되짚기 어려워지기 때문이다.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from extractor import extract as extractor
from extractor import keyword as kw_extractor
from extractor import promote as promoter
from gates import validate as gates
from llm import client as llm_client
import production
import verification


def main() -> int:
    ap = argparse.ArgumentParser(description="PCTC 기사 -> 사건 적재")
    ap.add_argument("--date", help="대상 일자 (YYYY-MM-DD). 없으면 전체")
    ap.add_argument("--limit", type=int, help="처리할 기사 수 상한")
    ap.add_argument("--no-llm", action="store_true",
                    help="LLM 추출을 끄고 규칙 기반만 사용")
    ap.add_argument("--model", default=llm_client.DEFAULT_MODEL,
                    help=f"후보: {', '.join(llm_client.KNOWN_MODELS)}")
    ap.add_argument("--out", help="적재된 그래프를 TTL 로 저장할 경로")
    ap.add_argument("--verbose", action="store_true", help="기사별 결과 출력")
    args = ap.parse_args()

    articles = extractor.load_articles(args.date)
    if not articles:
        where = args.date or "전체 일자"
        print(f"기사가 없다 ({where}). 먼저 collect.py 로 수집한다.",
              file=sys.stderr)
        return 1
    if args.limit:
        articles = articles[:args.limit]

    base = production.reference_graph()
    print(f"베이스 그래프 {len(base)} 트리플 / 기사 {len(articles)}건\n")

    use_llm = not args.no_llm
    if use_llm:
        if llm_client.available():
            print(f"[LLM] {llm_client.describe_backend()}\n", file=sys.stderr)
        else:
            print(f"[안내] {llm_client.describe_backend()} — "
                  "규칙 기반으로 추출한다.\n", file=sys.stderr)

    print("추출:")
    pairs = extractor.extract_many(base, articles, use_llm=use_llm,
                                   model=args.model, verbose=args.verbose)

    print("\n승격:")
    promotions = promoter.promote_many(base, pairs)
    merged = promoter.apply_promotions(base, promotions)
    verification.recompute(merged)
    verification.refresh_lifecycle(merged)

    # --- 집계 --------------------------------------------------------------
    relevant = [p for p in promotions if p.result.is_relevant]
    promoted = [p for p in promotions if p.ok and not p.duplicate]
    duplicates = [p for p in promotions if p.ok and p.duplicate]
    rejected = [p for p in promotions if p.rejected]
    by_reason = Counter(p.rejected.split(":")[0] for p in rejected)
    by_source = Counter(p.result.source for p in promotions)

    # 커버리지 신호는 무관 기사와 따로 센다. 둘을 합치면 '온톨로지에 없어서
    # 놓쳤다'가 '관련 없는 기사였다'로 위장되어, 확장 대상 규모가 실제보다
    # 작아 보인다.
    #
    # 같은 구멍이 추출기에 따라 다른 얼굴로 나타난다. LLM 은 모르는 개체의
    # 표기를 뽑아내므로 E1 미매칭으로 떨어지고(그래서 무엇이 없는지 이름이
    # 남는다), 규칙 기반은 아는 표기만 훑으므로 애초에 못 뽑는다. 둘 다
    # 세지 않으면 추출기를 바꿀 때마다 커버리지 수치가 튄다.
    unknown_entity = [p for p in promotions
                      if p.result.fallback_reason == kw_extractor.UNKNOWN_ENTITY
                      or p.rejected.startswith("E1")]

    print(f"  관련 판정   {len(relevant)}/{len(promotions)}건")
    print(f"  신규 사건   {len(promoted)}건")
    print(f"  중복 흡수   {len(duplicates)}건")
    print(f"  기각        {len(rejected)}건")
    for reason, n in by_reason.most_common():
        print(f"      {reason}: {n}")
    print(f"  커버리지 신호 {len(unknown_entity)}건 "
          f"(교란은 잡혔으나 그래프에 개체 없음)")
    for p in unknown_entity[:6]:
        alias = p.result.affected_entity_alias or "(표기 미추출)"
        print(f"      ? {alias}  <- {p.article.title[:50]}")

    if args.verbose:
        for p in promoted:
            print(f"      + {p.event_uri}  ({p.result.observed_type} / "
                  f"{p.result.propagation_type} / {p.result.certainty_level})")

    # --- 게이트 재검사 -----------------------------------------------------
    # 승격 단계에서 이미 E1/E2 를 걸었지만 여기서 다시 돌린다. 승격 로직이
    # 뚫렸을 때 그 사실이 드러나는 유일한 자리다. 두 번 도는 게 비용이
    # 아니라 목적이다.
    print("\n게이트 재검사:")
    results = gates.run_all(merged)
    for r in results:
        mark = "PASS" if r.passed else f"FAIL ({len(r.violations)}건)"
        print(f"  {r.gate} {r.description}: {mark}")
        for v in r.violations[:5]:
            print(f"      {v}")

    print(f"\n적재 후 그래프 {len(merged)} 트리플 "
          f"(+{len(merged) - len(base)})")
    print(f"추출 출처: {dict(by_source)}")

    # 폴백은 전부든 일부든 드러내야 한다. '전부 실패' 때만 경고하면,
    # 16/20 만 LLM 으로 처리된 상황이 'LLM 추출 성적'으로 보고된다.
    # 부분 폴백이 오히려 더 위험하다 — 숫자가 그럴듯해서 안 들여다본다.
    fallen = [p for p in promotions
              if p.result.source == "keyword" and p.result.fallback_reason]
    if use_llm and fallen:
        scope = "전부" if not by_source.get("llm") else f"{len(fallen)}건"
        print(f"  주의: {scope} 규칙 기반으로 처리됐다. LLM 추출 실패 사유:")
        for reason, n in Counter(
                p.result.fallback_reason for p in fallen).most_common(3):
            print(f"    - ({n}건) {reason[:170]}")

    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        merged.serialize(destination=str(path), format="turtle")
        print(f"\n저장: {path}")

    return 0 if gates.all_passed(results) else 1


if __name__ == "__main__":
    sys.exit(main())
