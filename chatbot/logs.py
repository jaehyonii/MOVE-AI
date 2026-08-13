"""
커버리지 로그 조회

    python chatbot/logs.py                    # 세 로그의 요약
    python chatbot/logs.py --name unmatched_alias --top 20
    python chatbot/logs.py --pull             # GCS -> 로컬 jsonl 로 내려받기

`logsink` 가 GCS 모드일 때 로그를 읽는 경로가 없으면 '쌓기만 하고 아무도
안 보는' 상태가 된다. 이 프로젝트에서 로그는 다음 할 일 목록이므로,
쌓는 쪽과 읽는 쪽이 같이 있어야 한다.

빈도순으로 내는 이유: 무엇을 먼저 만들지를 감이 아니라 횟수로 정하기
위해서다. `unmatched_alias` 는 온톨로지에 없는 개체, `unsupported_questions`
는 없는 템플릿, `rejected_events` 는 추출기가 어디서 틀리는가를 가리킨다.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter

import logsink
import paths

# 로그 이름 -> 빈도를 셀 필드. 그 로그가 무엇의 목록인지가 이 선택에 담긴다.
LOGS = {
    "unmatched_alias": ("alias", "온톨로지에 없는 개체"),
    "unsupported_questions": ("nearest_template", "없는 템플릿 (질문 유형)"),
    "rejected_events": ("reason", "추출됐으나 승격 실패"),
}


def _path(name: str):
    return paths.EVAL_DIR / f"{name}.jsonl"


def summarize(name: str, top: int) -> None:
    field, meaning = LOGS[name]
    records = logsink.read_all(_path(name))
    print(f"\n{name} — {meaning}: {len(records)}건")
    if not records:
        return
    for value, count in Counter(
            str(r.get(field, "")) for r in records).most_common(top):
        print(f"  {count:>4}  {value or '(빈 값)'}")


def pull() -> None:
    """GCS 의 객체들을 로컬 jsonl 로 합친다. 로컬 모드면 할 일이 없다."""
    if not logsink.bucket_name():
        print(f"로컬 모드다 ({paths.EVAL_DIR}). 내려받을 것이 없다.")
        return
    for name in LOGS:
        records = logsink.read_all(_path(name))
        target = _path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"{target} <- {len(records)}건")


def main() -> int:
    ap = argparse.ArgumentParser(description="커버리지 로그 조회")
    ap.add_argument("--name", choices=sorted(LOGS), help="이 로그만 본다")
    ap.add_argument("--top", type=int, default=10, help="빈도 상위 N개")
    ap.add_argument("--pull", action="store_true",
                    help="GCS 객체를 로컬 jsonl 로 합친다")
    args = ap.parse_args()

    print(f"sink: {logsink.describe()}")
    if args.pull:
        pull()
        return 0
    for name in ([args.name] if args.name else sorted(LOGS)):
        summarize(name, args.top)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
