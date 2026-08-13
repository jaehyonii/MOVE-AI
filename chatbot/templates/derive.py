"""
템플릿 결과에 붙는 결정론적 후처리

SPARQL 이 사실을 뽑고, 여기서 산술만 한다. LLM 은 이 파일 근처에도 오지 않는다.

**왜 SPARQL 안에서 계산하지 않는가**: 시각 뺄셈 결과를 시간 단위 숫자로
바꾸려면 duration 형변환이 필요한데, 그 동작이 엔진마다 다르다(CLAUDE.md
rdflib 함정 3). 통과 오프셋을 정수 시간으로 저장하고 `PT336H` 로 조립하는
것도 같은 회피책이다. 조용히 틀리느니 파이썬에서 명시적으로 계산한다.

**'예측'의 정의**: 여기서 내는 지연은 확률적 추정이 아니라 **하한선**이다.
사건 창이 끝나는 순간 통과한다고 가정했을 때의 값이며, 실제 지연은 이보다
클 수만 있다(대기 순번, 적체, 재급유). 그래서 컬럼 이름도 '최소 지연'이다.
분포나 기대값을 내놓으려면 공개 데이터에 없는 모델이 필요하고, 그건
'판정은 온톨로지가 한다'는 원칙을 깨는 지점이다.

**'앞으로'의 정의**: 향후 전망(`outlook_propagation`)이 계산하는 것은
**이미 그래프에 있는 사건** × **아직 지나지 않은 통과 지점** 뿐이다.
아직 일어나지 않은 사건은 다루지 않는다 — 그건 발생 확률 추정이고,
근거가 될 데이터가 없어 LLM 추측이 된다. 이 선을 넘는 순간 '모르는 것은
답하지 않는다'가 깨지므로, 미래는 **시각 비교 하나**로만 정의한다.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

# 후속 기항에 화물 인도가 걸려 있으면 '인도 지연', 아니면 '기항 지연'.
# 이 구분은 해석이 아니라 그래프 사실(dischargedAt + destinedFor)의 재표기다.
ISSUE_DELIVERY = "인도 지연"
ISSUE_PORTCALL = "기항 지연"

# '앞으로'의 기준 시각을 고정하고 싶을 때 쓰는 환경변수(ISO 8601).
# 합성 데이터는 시각축이 고정돼 있어서, 실제 시계가 그 축을 지나면 향후
# 전망이 영원히 0건이 된다. 그때 데이터를 미래로 밀지 말고 기준 시각을
# 옮긴다 — 데이터를 고치면 다른 템플릿의 골든셋 기대값까지 흔들린다.
AS_OF_ENV = "PCTC_AS_OF"


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _fmt(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def as_of() -> datetime:
    """
    '앞으로'의 기준 시각. 환경변수가 있으면 그것, 없으면 현재 시각.

    그래프의 시각 리터럴이 전부 naive(`2026-08-15T06:00:00`)이므로 여기도
    naive 로 맞춘다. tz-aware 와 섞으면 비교에서 TypeError 가 나는데, 그건
    조용한 오답이 아니라 요란한 실패라 차라리 낫다.
    """
    raw = os.environ.get(AS_OF_ENV, "").strip()
    if not raw:
        return datetime.now().replace(microsecond=0)
    parsed = _dt(raw)
    if parsed is None:
        raise ValueError(f"{AS_OF_ENV} 값을 ISO 8601 로 읽을 수 없다: {raw!r}")
    return parsed.replace(tzinfo=None)


def _propagate(rows: list[dict], *, since: datetime | None) -> list[dict]:
    """
    사건 창과 통과 예상 시각에서 최소 지연을 구하고 후속 기항에 전파한다.

        최소 지연 = max(0, 사건 종료 - 통과 예상)
        수정 ETA  = 기존 ETA + 최소 지연

    **한 항차가 사건에 걸리는 요충지를 둘 이상 지날 수 있다.** 홍해 사건은
    바브엘만데브와 수에즈를 함께 품으므로 극동-지중해 항차가 둘 다 걸린다.
    이때 지연은 합산하지 않고 **가장 늦게 풀리는 지점 하나로 정한다.** 배는
    두 지점을 순서대로 지나며, 앞 지점에서 밀린 시간은 뒤 지점의 대기에
    흡수되기 때문이다. 요충지별로 행을 남기면 같은 기항이 여러 번 나오고,
    읽는 사람은 그중 어느 값이 답인지 알 수 없다.

    기항마다 다시 밀리는 누적 지연은 모델링하지 않는다 — 항만별 처리능력
    가정이 필요하고, 우리에게 그 데이터가 없다.

    `since` 가 주어지면 **아직 지나지 않은 통과 지점만** 남기고, 지연이
    0 인 행도 버린다(사건 창이 통과 전에 끝나는 경우 — 겹침 판정에는
    걸리지만 실제로 밀리는 것은 없다). 이 두 필터가 '이미 벌어진 일'과
    '앞으로 닿는 일'을 가르는 유일한 기준이며, 둘 다 시각 비교다.
    """
    # (항차, 기항 순번, 화물) 단위로 최대 지연만 남긴다.
    best: dict[tuple, dict] = {}
    for r in rows:
        transit = _dt(r.get("transitTime"))
        event_end = _dt(r.get("ee"))
        eta = _dt(r.get("eta"))
        if transit is None or event_end is None:
            continue                    # 시각이 없으면 지연을 말할 수 없다
        if since is not None and transit < since:
            continue                    # 이미 지난 지점은 '앞으로'가 아니다

        gap = event_end - transit
        delay_hours = max(0, int(gap.total_seconds() // 3600))
        if since is not None and delay_hours == 0:
            continue                    # 통과 전에 풀리는 사건은 문제가 아니다

        key = (r.get("voyageId"), r.get("seq"), r.get("cargoType"),
               r.get("destName"))
        prior = best.get(key)
        if prior is not None and int(prior["delayHours"]) >= delay_hours:
            continue

        best[key] = {
            "voyageId": r.get("voyageId"),
            "vesselName": r.get("vesselName"),
            "chokeName": r.get("chokeName"),
            # 사건 기준 템플릿에는 이 컬럼이 없다(사건이 이미 파라미터라
            # 한 건뿐이다). 향후 전망에서는 어느 사건 때문인지가 답의
            # 절반이므로 함께 낸다.
            "eventLabel": r.get("eventLabel"),
            "transitTime": r.get("transitTime"),
            "delayHours": str(delay_hours),
            "seq": r.get("seq"),
            "portName": r.get("portName"),
            "eta": r.get("eta"),
            "revisedEta": _fmt(eta + timedelta(hours=delay_hours)) if eta else None,
            "issue": ISSUE_DELIVERY if r.get("destName") else ISSUE_PORTCALL,
            "cargoType": r.get("cargoType"),
            "units": r.get("units"),
            "destName": r.get("destName"),
            # 지연 하한선은 계산값이지 관측값이 아니다. 확신 수준을 원 화물의
            # 값으로 덮어쓰지 않고 'estimated' 로 고정한다 — E5(확신 표기)의
            # 취지는 '이 숫자가 어디서 왔는지'를 감추지 않는 것이다.
            "certainty": "estimated",
        }

    # 정렬을 여기서 다시 하는 이유: dict 로 묶는 순간 SPARQL 의 ORDER BY 가
    # 의미를 잃는다. 항차 -> 기항 순번이 읽는 순서다.
    return sorted(best.values(),
                  key=lambda r: (r["voyageId"] or "", int(r["seq"] or 0)))


def delay_propagation(rows: list[dict]) -> list[dict]:
    """지목된 사건 하나의 지연 전파. 과거·현재·미래를 가리지 않는다."""
    return _propagate(rows, since=None)


def cargo_buffer(rows: list[dict]) -> list[dict]:
    """
    화물의 요구 도착일까지 남은 여유(버퍼)를 일 단위로 낸다.

        버퍼 = 요구 도착일 - 입항 예정

    같은 3일 지연이라도 화물마다 심각도가 다르다는 실무 감각이 이 계산의
    전부다. 다만 **심각도를 점수로 매기지 않는다** — 여유일과 요구일을
    그대로 내고, 그게 급한지는 읽는 사람이 판단한다. 여기에 '위험' 같은
    라벨을 붙이는 순간 그건 우리가 만든 판정이지 그래프의 사실이 아니다.

    여유가 음수면 계획 자체가 요구일을 못 맞춘다는 뜻이라 그대로 낸다.
    0 으로 깎으면 '빠듯함'과 '이미 늦음'이 같은 값이 된다.
    """
    out = []
    for r in rows:
        eta = _dt(r.get("eta"))
        required = _dt(r.get("required"))
        buffer_days = None
        if eta is not None and required is not None:
            buffer_days = str(round((required - eta).total_seconds() / 86400, 1))
        out.append({**r, "bufferDays": buffer_days})
    return out


def plan_vs_actual(rows: list[dict]) -> list[dict]:
    """
    기항별 계획 대비 실제 편차를 시간 단위로 낸다.

    실제 시각이 없는 기항(아직 안 지난 기항)은 편차를 비워 둔다. 0 으로
    채우면 '정시 도착'과 '아직 도착 안 함'이 같은 값이 되는데, 둘은 정반대
    사실이다.
    """
    out = []
    for r in rows:
        row = dict(r)
        for planned_key, actual_key, out_key in (
                ("eta", "actualEta", "etaDiffHours"),
                ("etd", "actualEtd", "etdDiffHours")):
            planned, actual = _dt(r.get(planned_key)), _dt(r.get(actual_key))
            row[out_key] = (
                str(int((actual - planned).total_seconds() // 3600))
                if planned is not None and actual is not None else None)
        out.append(row)
    return out


def outlook_propagation(rows: list[dict]) -> list[dict]:
    """
    아직 지나지 않은 통과 지점에 걸리는 사건만 남긴 지연 전파.

    `delay_propagation` 과 산술은 완전히 같다. 다른 것은 기준 시각 필터
    하나뿐이며, 그래서 '향후 전망'이 새로운 추론이 아니라 **같은 계산의
    부분집합**임이 코드에서 드러난다.
    """
    return _propagate(rows, since=as_of())
