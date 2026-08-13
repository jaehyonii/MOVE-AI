"""
배포된 web 서비스 스모크 테스트

    python deploy/smoke_web.py https://pctc-web-xxxx.run.app

web 은 공개라 토큰이 필요 없다. **그게 검사 대상 중 하나다** — web 이 공개인
것은 의도지만, web 을 통해 chatbot 이 그대로 노출되면 안 된다.

로컬에서 통과한 것을 다시 세지 않고, 배포에서만 달라지는 것을 본다:

  - `CHATBOT_URL` 이 런타임 주입인데 코드가 그걸 읽는가.
    빌드 시점에 `process.env` 를 상수로 굳히면 기본값(localhost)이 박히고,
    컨테이너 안에는 그 포트에 아무것도 없어 전 요청이 실패한다.
    로컬 개발에서 실제로 이 버그를 만났다.
  - 메타데이터 서버로 ID 토큰을 받아 비공개 chatbot 을 부르는가.
    로컬에서는 `CHATBOT_ID_TOKEN` 으로 우회하므로 여기서만 증명된다.
  - 서버가 chatbot URL 을 브라우저로 흘리지 않는가.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def call(base: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base.rstrip("/") + path, data=data,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    base = sys.argv[1].rstrip("/")
    failures: list[str] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        print(f"  {'PASS' if ok else 'FAIL'}  {label}"
              + (f"  — {detail}" if detail else ""))
        if not ok:
            failures.append(label)

    print(f"\n대상: {base}\n")

    # --- 1. 페이지가 뜨는가 ---------------------------------------------
    print("1. 페이지")
    with urllib.request.urlopen(base + "/", timeout=60) as r:
        html = r.read().decode("utf-8")
    check("HTML 응답", "MOVE INSIGHT" in html, f"{len(html)} bytes")

    # chatbot 은 비공개다. 그 주소가 번들에 섞여 브라우저로 나가면 안 된다.
    check("chatbot URL 이 브라우저로 새지 않음",
          "run.app" not in html or "pctc-chatbot" not in html,
          "pctc-chatbot 문자열 없음" if "pctc-chatbot" not in html
          else "번들에 노출됨")

    # 걷어낸 목업 지표가 정말 사라졌는지. 백엔드가 만들지 않는 값이라
    # 남아 있으면 프런트가 지어낸 것이다.
    for gone in ("위기 지수", "risk-ring", "즉시 검토 필요"):
        check(f"목업 지표 제거: {gone}", gone not in html)

    # --- 2. 런타임 환경변수 + 메타데이터 토큰 ----------------------------
    # 이 한 건이 통과하면 CHATBOT_URL 주입과 ID 토큰 발급이 둘 다 된 것이다.
    print("\n2. chatbot 연동 (런타임 env + 메타데이터 ID 토큰)")
    events = call(base, "/api/events")
    # 운영 모드에서 0건은 정상이다. 검증을 통과한 진행 중 사건이 없다는 뜻이며,
    # 합성 사건으로 채우지 않는 것이 요구사항이다.
    check("사건 목록 조회", isinstance(events, list),
          f"검증 사건 {len(events)}건" if isinstance(events, list) else str(events)[:80])

    # --- 3. 판정 경로 ----------------------------------------------------
    print("\n3. 판정")
    a = call(base, "/api/ask",
             {"question": "수에즈 막히면 우리 항차 뭐가 걸려?"})
    d = a.get("decision") or {}
    check("답변 성공", a["ok"], f"{a['row_count']}건 / {a['elapsed_ms']}ms")
    check("LLM 라우팅", d.get("source") == "llm",
          d.get("fallback_reason") or "폴백 아님")

    # --- 3b. v0.4 템플릿이 실제로 배포됐는가 ------------------------------
    # 코드를 고쳐도 이미지를 다시 굽지 않으면 배포된 쪽은 옛 템플릿만
    # 서비스한다. 그 상태는 오류가 아니라 **다른 템플릿으로 그럴듯하게
    # 답하는** 상태라 눈으로는 구분되지 않는다. 사건과 무관한 질문을
    # 하나 던져 확인한다 — 13종 시절에는 답할 수 없던 형태다.
    print("\n3b. v0.4 템플릿 배포 확인")
    fit = call(base, "/api/ask",
               {"question": "브레머하펜에 우리 배 다 들어갈 수 있어?"})
    fd = fit.get("decision") or {}
    check("제약 대조 템플릿으로 라우팅", fd.get("template") == "VESSEL_PORT_FIT",
          f"template={fd.get('template')}")
    check("흘수 초과 선박이 결과에 드러남",
          any(r.get("fit") == "흘수 초과" for r in fit.get("rows", [])),
          f"{fit.get('row_count')}행")

    # --- 4. 범위 방어 ----------------------------------------------------
    print("\n4. 범위 방어")
    adv = call(base, "/api/ask", {"question": "수에즈 대신 어디로 우회해야 해?"})
    check("우회 권고를 거절",
          not adv["ok"] and (adv.get("failure") or {}).get("kind") == "advisory",
          f"kind={(adv.get('failure') or {}).get('kind')}, rows={adv['row_count']}")

    # --- 5. 잘못된 요청 ---------------------------------------------------
    print("\n5. 입력 검증")
    try:
        call(base, "/api/ask", {"question": "   "})
        check("빈 질문 거부", False, "통과해 버렸다")
    except urllib.error.HTTPError as e:
        check("빈 질문 거부", e.code == 400, f"HTTP {e.code}")

    print("\n" + "=" * 60)
    if failures:
        print(f"실패 {len(failures)}건: {', '.join(failures)}")
        return 1
    print("web 스모크 전 항목 통과")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
