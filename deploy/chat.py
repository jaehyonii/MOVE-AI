"""
배포된 chatbot 과 대화하는 CLI

    python deploy/chat.py                      # 대화형
    python deploy/chat.py "수에즈 막히면 뭐가 걸려?"   # 단발
    python deploy/chat.py --url https://... "질문"

`chatbot/ask.py` 와 무엇이 다른가: ask.py 는 그래프를 **자기 프로세스 안에서**
빌드해 직접 조회한다. 이건 HTTP 로 배포된 서비스에 묻는다. 그래서 이 CLI 가
답을 만들지 않는다 — 판정도 서술도 서버에서 끝나고, 여기서는 마크다운을
그대로 출력한다. 클라이언트가 표를 다시 그리기 시작하면 CLI 와 web 이 서로
다른 경고를 보여주게 되고, 그건 이 시스템에서 가장 위험한 실패
('엉뚱한 질문에 대한 맞는 답')를 사용자마다 다르게 노출하는 일이다.

chatbot 은 비공개라 ID 토큰이 필요하다(`gcloud auth print-identity-token`).
URL 은 `--url` 또는 `PCTC_CHATBOT_URL` 로 준다.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

DEFAULT_URL_ENV = "PCTC_CHATBOT_URL"

_token: str | None = None


def identity_token() -> str:
    """토큰은 1시간 유효하다. 질문마다 gcloud 를 부르면 매번 1~2초가 붙는다."""
    global _token
    if _token is None:
        out = subprocess.run(["gcloud", "auth", "print-identity-token"],
                             capture_output=True, text=True, shell=True)
        if out.returncode != 0:
            raise SystemExit(
                "ID 토큰을 받지 못했다. 'gcloud auth login' 을 먼저 하라.\n"
                + out.stderr.strip())
        _token = out.stdout.strip()
    return _token


def request(url: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url.rstrip("/") + path, data=data,
        headers={"Authorization": f"Bearer {identity_token()}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def show(answer: dict) -> None:
    """서버가 만든 마크다운을 그대로 낸다. 여기서 새로 판정하지 않는다."""
    print()
    print(answer["markdown"])
    print(f"_({answer['elapsed_ms'] / 1000:.1f}s)_")


def help_text(url: str) -> str:
    lines = ["\n답할 수 있는 질문 유형:\n"]
    for tpl in request(url, "/templates"):
        need = ", ".join(f"{n}({c})" for n, c in tpl["params"].items()) or "없음"
        lines.append(f"  · {tpl['title']}")
        lines.append(f"      {tpl['when']}")
        lines.append(f"      필요 개체: {need}\n")
    return "\n".join(lines)


def events_text(url: str) -> str:
    rows = request(url, "/events")
    if not rows:
        return "\n그래프에 사건이 없다.\n"
    out = ["\n지금 그래프에 있는 사건:\n"]
    for r in rows:
        out.append(f"  · {r['eventLabel']}  "
                   f"[{str(r['observedType']).split('#')[-1]}] "
                   f"{r['targetName']} / {str(r['eventStart'])[:10]}~"
                   f"{str(r['eventEnd'])[:10]}")
    return "\n".join(out) + "\n"


def chat(url: str) -> int:
    h = request(url, "/health")
    print(f"""
PCTC 해상교란 진단 — {url}
────────────────────────────────────────────────────────────────────
그래프 {h['triples']} 트리플 / 템플릿 {h['templates']}종
라우팅 {h['routing_backend']}
기준 시각 {h['as_of']} / 로그 {h['log_sink']}

  /help      어떤 질문에 답할 수 있는지
  /events    지금 그래프에 있는 사건 목록
  /quit      종료
────────────────────────────────────────────────────────────────────
합성 데이터 기반이다. 실제 운항 판단에 쓰지 않는다.
대응 권고(대체 항만·우회 등)는 서비스 범위 밖이라 답하지 않는다.
""")

    while True:
        try:
            q = input("\n질문> ").strip().lstrip("﻿​")
        except (EOFError, KeyboardInterrupt):
            print("\n종료한다.")
            return 0
        if not q:
            continue
        if q in ("/quit", "/exit", "quit", "exit", "종료"):
            return 0
        if q in ("/help", "help", "?"):
            print(help_text(url))
            continue
        if q in ("/events", "/e"):
            print(events_text(url))
            continue
        try:
            show(request(url, "/ask", {"question": q}))
        except urllib.error.HTTPError as e:
            # 한 질문이 실패해도 세션은 유지한다. 라우팅 실패는 서버가 200 으로
            # 이름 붙여 돌려주므로, 여기 오는 건 진짜 사고다.
            print(f"\n요청 실패: HTTP {e.code} {e.read().decode()[:300]}")
        except Exception as e:
            print(f"\n처리 중 예외: {type(e).__name__}: {e}")


def main() -> int:
    ap = argparse.ArgumentParser(description="배포된 PCTC chatbot 과 대화")
    ap.add_argument("question", nargs="*", help="질문 (없으면 대화형)")
    ap.add_argument("--url", default=os.environ.get(DEFAULT_URL_ENV, ""),
                    help=f"chatbot URL (기본: ${DEFAULT_URL_ENV})")
    args = ap.parse_args()

    if not args.url:
        raise SystemExit(
            f"chatbot URL 이 필요하다. --url 로 주거나 {DEFAULT_URL_ENV} 를 설정하라.")

    if not args.question:
        return chat(args.url)
    show(request(args.url, "/ask", {"question": " ".join(args.question)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
