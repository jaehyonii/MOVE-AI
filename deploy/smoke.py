"""
배포된 chatbot 서비스 스모크 테스트

    python deploy/smoke.py https://pctc-chatbot-xxxx.run.app

chatbot 은 비공개라 ID 토큰이 필요하다. `gcloud auth print-identity-token`
으로 받는다(로컬 사용자 자격증명 기준). 실제 web 서비스는 메타데이터
서버에서 같은 종류의 토큰을 받는다.

로컬에서 통과한 것이 배포에서도 통과하는지가 아니라, **배포에서만 달라지는
것**을 본다:
  - PORT 바인딩 (Cloud Run 이 주입하는 포트로 실제로 듣는가)
  - 런타임 서비스 계정으로 Vertex 가 되는가 (ADC 파일 없이)
  - 커버리지 로그가 GCS 로 나가는가 (컨테이너 파일시스템이 아니라)
"""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request


def identity_token() -> str:
    out = subprocess.run(
        ["gcloud", "auth", "print-identity-token"],
        capture_output=True, text=True, shell=True)
    if out.returncode != 0:
        raise SystemExit(f"ID 토큰을 받지 못했다: {out.stderr.strip()}")
    return out.stdout.strip()


def call(base: str, path: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base.rstrip("/") + path, data=data,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    base = sys.argv[1]
    token = identity_token()
    failures: list[str] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        print(f"  {'PASS' if ok else 'FAIL'}  {label}"
              + (f"  — {detail}" if detail else ""))
        if not ok:
            failures.append(label)

    print(f"\n대상: {base}\n")

    # --- 1. 인증 없이는 막혀야 한다 -------------------------------------
    # 공개로 열려 있으면 누구나 /ask 를 호출할 수 있고, 그건 곧 남이 우리
    # Vertex 비용을 쓴다는 뜻이다. 이건 성능이 아니라 보안 검사다.
    print("1. 접근 제어")
    try:
        urllib.request.urlopen(base.rstrip("/") + "/health", timeout=30)
        check("토큰 없이는 거부", False, "인증 없이 열려 있다")
    except urllib.error.HTTPError as e:
        check("토큰 없이는 거부", e.code in (401, 403), f"HTTP {e.code}")

    # --- 2. /health ------------------------------------------------------
    print("\n2. 기동 상태")
    health = call(base, "/health", token)
    check("PORT 바인딩 + 그래프 빌드", health["triples"] > 1000,
          f"{health['triples']} 트리플 / 템플릿 {health['templates']}종")
    check("기준 시각 주입", bool(health["as_of"]), health["as_of"])
    # 런타임 서비스 계정으로 Vertex 가 되는지. ADC 파일 마운트 없이 되어야 한다.
    check("Vertex 자격증명", health["llm_available"], health["routing_backend"])
    # 컨테이너 로컬 경로면 인스턴스가 죽을 때 로그가 함께 사라진다.
    check("로그 sink 가 GCS", health["log_sink"].startswith("gs://"),
          health["log_sink"])

    # --- 3. 판정 경로 ----------------------------------------------------
    print("\n3. 판정")
    a = call(base, "/ask", token,
             {"question": "수에즈 막히면 우리 항차 뭐가 걸려?"})
    check("답변 성공", a["ok"], f"{a['row_count']}건 / {a['elapsed_ms']}ms")
    check("LLM 라우팅", (a["decision"] or {}).get("source") == "llm",
          (a["decision"] or {}).get("fallback_reason") or "폴백 아님")
    check("템플릿 선택", (a["decision"] or {}).get("template")
          == "EXPOSURE_BY_CHOKEPOINT",
          str((a["decision"] or {}).get("template")))

    # --- 4. 범위 방어 ----------------------------------------------------
    # 이 시스템에서 가장 위험한 실패는 '엉뚱한 질문에 대한 맞는 답'이다.
    print("\n4. 범위 방어")
    adv = call(base, "/ask", token, {"question": "수에즈 대신 어디로 우회해야 해?"})
    check("우회 권고를 거절", not adv["ok"]
          and adv["failure"]["kind"] == "advisory",
          f"kind={(adv['failure'] or {}).get('kind')}, rows={adv['row_count']}")

    # --- 5. 커버리지 로그이 실제로 GCS 에 쌓이는가 ------------------------
    # 없는 지점을 물어 미매칭을 일으킨다. 로그가 안 쌓이면 커버리지 지표가
    # 조용히 0이 되는데, 그게 이 배포에서 가장 깨지기 쉬운 자리다.
    print("\n5. 커버리지 로그")
    miss = call(base, "/ask", token, {"question": "파나마 운하 막히면 뭐가 걸려?"})
    check("미매칭이 실패로 이름 붙는다", not miss["ok"]
          and miss["failure"]["kind"] in ("unmatched", "entity_missing"),
          (miss["failure"] or {}).get("kind", "-"))
    print("      (GCS 적재 확인: gcloud storage ls gs://<버킷>/eval/unmatched_alias/)")

    print("\n" + "=" * 60)
    if failures:
        print(f"실패 {len(failures)}건: {', '.join(failures)}")
        return 1
    print("스모크 전 항목 통과")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
