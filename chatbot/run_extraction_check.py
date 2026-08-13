"""
추출 경로 검증 (음성 대조군 포함)

`run_vertical_slice.py` 와 같은 성격의 물건이다. 통과만 확인하는 테스트는
"게이트가 항상 통과한다"와 "게이트가 옳다"를 구분하지 못하므로, **일부러
틀린 입력을 넣어 막히는지**까지 본다.

여기서 확인하는 것
  1. 스키마 강제      온톨로지에 없는 값은 Pydantic 이 거부하는가
  2. 조건부 필수      관련 있다면서 속이 빈 결과가 통과하는가
  3. E1 인스턴스 실재  모르는 표기가 사건으로 승격되는가
  4. E2 사전 차단      경로위기인데 항만을 때리는 분류가 승격되는가
  5. E2 사후 게이트    승격을 우회해 직접 주입해도 잡히는가
  6. 중복 억제        같은 사건을 두 번 넣으면 두 개가 되는가
  7. 시각 대체        시작 시각이 없을 때 게재 시각으로 채우는가

LLM 을 호출하지 않는다. 검증 대상은 추출 결과를 **받은 뒤**의 경로이고,
그 경로는 모델과 무관하게 결정론적이어야 한다.
"""

from __future__ import annotations

import sys

from pydantic import ValidationError
from rdflib import Graph

import build_ontology as bo
from extractor.extract import Article
from extractor import promote as promoter
from gates import validate as gates
from llm.models import ExtractionResult
from run_cq import PREFIXES
from scenarios.fake_events import load_instances

PASS, FAIL = "PASS", "FAIL"
_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    _results.append((name, ok, detail))
    print(f"  [{PASS if ok else FAIL}] {name}" + (f" — {detail}" if detail else ""))


def _alias_of(g: Graph, cls: str) -> str:
    """그래프에서 해당 클래스 인스턴스의 표기 하나를 가져온다."""
    q = PREFIXES + f"""
        SELECT ?name WHERE {{
          ?x a pctc:{cls} .
          {{ ?x pctc:hasAlias ?name }} UNION {{ ?x pctc:placeName ?name }}
        }} LIMIT 1"""
    rows = list(g.query(q))
    if not rows:
        raise SystemExit(f"그래프에 pctc:{cls} 표기가 없다 — 검증 불가")
    return str(rows[0][0])


def _article(title: str = "테스트 기사", seendate: str = "20260812T000000Z"):
    return Article(url=f"https://example.test/{abs(hash(title))}",
                   title=title, domain="example.test",
                   seendate=seendate, sourceTier=3)


def main() -> int:
    base = bo.build()
    print(f"\n베이스 그래프 {len(base)} 트리플\n")

    chokepoint = _alias_of(base, "Chokepoint")
    port = _alias_of(base, "Port")
    print(f"검증용 표기: 요충지 '{chokepoint}' / 항만 '{port}'\n")

    # --- 1. 스키마 강제 -------------------------------------------------
    print("1. 스키마 강제 (온톨로지 밖의 값 거부)")
    for field, bad in [("observed_type", "AlienInvasion"),
                       ("propagation_type", "VibeCrisis"),
                       ("certainty_level", "prettySure")]:
        kwargs = dict(is_relevant=True, observed_type="PortStrike",
                      affected_entity_alias=port,
                      propagation_type="ShippingSystemCrisis")
        kwargs[field] = bad          # 정상 값 하나만 불량으로 바꾼다
        try:
            ExtractionResult(**kwargs)
            check(f"{field}='{bad}' 거부", False, "통과해 버렸다")
        except ValidationError:
            check(f"{field}='{bad}' 거부", True)

    # --- 2. 조건부 필수 -------------------------------------------------
    print("\n2. 조건부 필수 (관련 있다면서 속이 빈 결과)")
    try:
        ExtractionResult(is_relevant=True, evidence_span="뭔가 있었다")
        check("빈 페이로드 거부", False, "통과해 버렸다")
    except ValidationError as e:
        check("빈 페이로드 거부", True, str(e).count("Value error") and "검증기 작동" or "")

    # 무관 기사는 비어 있어도 정상이어야 한다 (과잉 차단 확인)
    try:
        ExtractionResult(is_relevant=False, evidence_span="배경 해설")
        check("무관 기사는 비어도 허용", True)
    except ValidationError as e:
        check("무관 기사는 비어도 허용", False, str(e)[:80])

    # --- 3. E1 인스턴스 실재 --------------------------------------------
    print("\n3. E1 — 그래프에 없는 표기")
    ghost = ExtractionResult(
        is_relevant=True, observed_type="RegulatoryRestriction",
        affected_entity_alias="크라켄 해협", propagation_type="RouteCrisis",
        certainty_level="estimated", evidence_span="크라켄 해협 통항 중단")
    p = promoter.promote(base, _article("크라켄 해협 통항 중단"), ghost,
                         log_misses=False)
    check("모르는 표기는 승격 차단", p.rejected.startswith("E1"), p.rejected[:60])

    # --- 4. E2 사전 차단 -------------------------------------------------
    print("\n4. E2 — 경로위기인데 대상이 항만")
    misclassified = ExtractionResult(
        is_relevant=True, observed_type="PortStrike",
        affected_entity_alias=port, propagation_type="RouteCrisis",
        certainty_level="estimated", evidence_span="파업")
    p = promoter.promote(base, _article("항만 파업"), misclassified,
                         log_misses=False)
    check("잘못된 경로위기 분류 차단", p.rejected.startswith("E2"), p.rejected[:70])

    # 같은 사건을 올바른 전파유형으로 바꾸면 통과해야 한다 (과잉 차단 확인)
    corrected = misclassified.model_copy(
        update={"propagation_type": "ShippingSystemCrisis"})
    p_ok = promoter.promote(base, _article("항만 파업"), corrected,
                            log_misses=False)
    check("올바른 분류는 통과", p_ok.ok, p_ok.rejected[:70] or p_ok.event_uri)

    # --- 4b. E2 완화의 경계 ----------------------------------------------
    # 요충지를 품은 해역은 인정한다(홍해 보도가 그렇다). 다만 '해역이면
    # 무조건 통과'가 되면 E2 가 무력해지므로, 요충지가 없는 해역은 여전히
    # 막혀야 한다. 완화한 규칙은 완화의 경계를 같이 검사해야 의미가 있다.
    print("\n4b. E2 완화 — 요충지를 품은 해역만 인정")
    sea = ExtractionResult(
        is_relevant=True, observed_type="ArmedConflict",
        affected_entity_alias="Red Sea", propagation_type="RouteCrisis",
        certainty_level="estimated", evidence_span="Red Sea attack")
    p = promoter.promote(base, _article("홍해 상선 피격"), sea, log_misses=False)
    check("요충지를 품은 해역은 통과", p.ok, p.rejected[:70] or p.event_uri)

    # 요충지를 품지 않은 해역을 임시로 만들어 막히는지 본다
    lonely = Graph()
    bo._bind(lonely)
    for t in base:
        lonely.add(t)
    load_instances(lonely, [
        ("SEA_LONELY_TEST", "SeaArea", {
            "placeName": "요충지 없는 해역",
            "hasAlias": ["텅빈바다"]}),
    ])
    bo.materialize_subclass_types(lonely)
    orphan = sea.model_copy(update={"affected_entity_alias": "텅빈바다"})
    p = promoter.promote(lonely, _article("텅빈바다 사건"), orphan,
                         log_misses=False)
    check("요충지 없는 해역은 차단", p.rejected.startswith("E2"),
          p.rejected[:70] or "통과해 버렸다")

    # --- 5. E2 사후 게이트 (음성 대조군) ---------------------------------
    print("\n5. E2 사후 게이트 — 승격을 우회해 직접 주입")
    broken = Graph()
    bo._bind(broken)
    for t in base:
        broken.add(t)
    # promote() 를 거치지 않고 위반 사건을 그래프에 직접 심는다.
    # 승격 로직이 뚫렸을 때 게이트가 마지막 방어선이 되는지 보는 것이다.
    port_uri = list(broken.query(
        PREFIXES + "SELECT ?x WHERE { ?x a pctc:Port } LIMIT 1"))[0][0]
    load_instances(broken, [
        ("EVT_NEGCTRL_TEST", "PortCongestion", {
            "label": "[음성대조군] 요충지 없는 경로위기",
            "affects": str(port_uri).split("#")[-1],
            "hasPropagationType": "RouteCrisis",
            "eventStart": "2026-08-12T00:00:00",
            "eventStatus": "ongoing"}),
    ])
    bo.materialize_subclass_types(broken)
    e2 = gates.gate_e2(broken)
    check("주입된 위반을 게이트가 검출", not e2.passed,
          f"{len(e2.violations)}건 검출" if e2.violations else "검출 실패")

    # 대조: 정상 그래프에서는 통과해야 한다
    check("정상 그래프는 통과", gates.gate_e2(base).passed)

    # --- 6. 중복 억제 -----------------------------------------------------
    print("\n6. 중복 억제 — 같은 사건 2건")
    good = ExtractionResult(
        is_relevant=True, observed_type="RegulatoryRestriction",
        affected_entity_alias=chokepoint, propagation_type="RouteCrisis",
        certainty_level="estimated", evidence_span="통항 제한")
    pairs = [(_article("통항 제한 보도 1"), good),
             (_article("통항 제한 보도 2"), good)]
    promos = promoter.promote_many(base, pairs, log_misses=False)
    new_events = [x for x in promos if x.ok and not x.duplicate]
    dups = [x for x in promos if x.duplicate]
    check("사건은 1건만 생성", len(new_events) == 1, f"신규 {len(new_events)}건")
    check("두 번째는 중복으로 흡수", len(dups) == 1, f"중복 {len(dups)}건")

    merged = promoter.apply_promotions(base, promos)
    # 중복이어도 기사는 둘 다 붙어야 A3(복수 출처)의 입력이 된다
    evidence_q = PREFIXES + f"""
        SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE {{
          ?a a pctc:NewsArticle ; pctc:reportsEvent pctc:{new_events[0].event_uri} }}"""
    n_evidence = int(list(merged.query(evidence_q))[0][0])
    check("중복 기사도 근거로 연결", n_evidence == 2, f"기사 {n_evidence}건 연결")

    # --- 7. 시각 대체 -----------------------------------------------------
    print("\n7. 시각 대체 — 사건 시작 시각이 없을 때")
    check("게재 시각으로 대체", new_events[0].event_uri.endswith("20260812"),
          new_events[0].event_uri)

    no_date = _article("날짜 없는 기사", seendate="")
    p = promoter.promote(base, no_date, good, log_misses=False)
    check("게재 시각도 없으면 기각", bool(p.rejected), p.rejected[:60])

    # --- 요약 -------------------------------------------------------------
    passed = sum(1 for _, ok, _ in _results if ok)
    print("\n" + "=" * 68)
    print(f"추출 경로 검증 {passed}/{len(_results)} 통과")
    if passed != len(_results):
        for name, ok, detail in _results:
            if not ok:
                print(f"  FAIL {name}: {detail}")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    sys.exit(main())
