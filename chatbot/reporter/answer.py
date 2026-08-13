"""
질의응답 답변 렌더러

`render.py` 와 같은 원칙 아래 있다: 여기서 새로 판정하지 않는다. 모든 수치는
SPARQL 결과 행에서만 오고, 이 파일이 하는 일은 행을 사람이 읽는 표로 옮기고
어느 템플릿·어느 개체로 답했는지 밝히는 것뿐이다.

이 파일에 조건 분기로 위험도를 매기거나 "따라서 ○○해야 한다"를 쓰는 코드가
생기면, 그건 판정과 권고가 서술 계층으로 새어나온 것이다.
"""

from __future__ import annotations

from router.dispatch import Answer
from templates import derive as derivers
from templates.registry import TEMPLATES

# 컬럼명 -> 한국어 표기. 없으면 원래 이름을 그대로 쓴다.
COLUMN_LABELS = {
    "voyageId": "항차", "vesselName": "선박", "chokeName": "요충지",
    "eventLabel": "사건", "etd": "구간 출항(ETD)", "transitTime": "통과 예상",
    "unitsTotal": "적재 대수(합)", "seq": "기항 순번", "portName": "기항 항만",
    "eta": "입항 예정", "cargoType": "화물", "units": "대수",
    "destName": "최종 수요지", "certainty": "확신 수준", "headline": "표제",
    "sourceName": "출처", "sourceTier": "신뢰 등급", "publishedAt": "게재 시각",
    "articleUrl": "원문", "evidenceQuote": "근거 발췌", "sourceCount": "독립 출처",
    "verificationState": "검증 상태",
    "observedType": "관측 유형", "targetName": "영향 지점",
    "eventStart": "시작", "eventEnd": "종료", "eventStatus": "상태",
    "clusterLabel": "클러스터", "lifecycleState": "수명주기",
    "propType": "전파 유형", "routeLabel": "항로", "laneName": "트레이드레인",
    "locode": "LOCODE",
    "delayHours": "최소 지연(h)", "revisedEta": "수정 입항 예정",
    "issue": "발생 문제", "clauseRef": "약관 조항", "clauseTitle": "조항 제목",
    "clauseEffect": "계약상 효과", "clauseText": "원문 발췌",
    # --- v0.4 템플릿 ---
    "maxDraft": "항만 최대 흘수", "designDraft": "설계 흘수", "loa": "선장(m)",
    "beam": "선폭(m)", "airDraft": "수면상 높이(m)", "ceuCapacity": "적재 능력(CEU)",
    "fit": "제약 판정", "cpMaxDraft": "통항 최대 흘수", "cpMaxBeam": "통항 최대 선폭",
    "cpMaxAirDraft": "통항 최대 높이",
    "categoryName": "화물 범주", "required": "요구 도착일", "bufferDays": "여유(일)",
    "zoneName": "규제 권역", "regName": "규제", "effectiveFrom": "발효일",
    "regulationScope": "적용 범위",
    "terminalName": "터미널", "slotStart": "슬롯 시작", "slotEnd": "슬롯 종료",
    "slotAvailable": "가용", "intervalDays": "슬롯 간격(일)",
    "avgDwellHours": "평균 체류(h)",
    "customerName": "고객사", "lotId": "선적 건", "lotUnits": "선적 대수",
    "notificationStatus": "통지 상태", "draftedAt": "초안 작성",
    "sentAt": "발송", "approvedBy": "승인자",
    "actualEta": "실제 입항", "actualEtd": "실제 출항",
    "etaDiffHours": "입항 편차(h)", "etdDiffHours": "출항 편차(h)",
    "exposureLevel": "노출 등급", "assessedAt": "판정 시각",
    "predictedDelayDays": "예측 지연(일)", "actualDelayDays": "실제 지연(일)",
    "assessmentOutcome": "판정 결과",
}

_NA = "-"


def _fmt(value) -> str:
    if value in (None, ""):
        return _NA
    s = str(value)
    if "#" in s:
        s = s.split("#")[-1]
    if "T" in s and len(s) >= 16 and s[:4].isdigit():
        return s.replace("T", " ")[:16]
    return s


def _table(columns: list[str], rows: list[dict]) -> str:
    headers = [COLUMN_LABELS.get(c, c) for c in columns]
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_fmt(r.get(c)) for c in columns) + " |")
    return "\n".join(out)


def note_text(text: str) -> str:
    """템플릿 각주의 `{as_of}` 를 기준 시각으로 치환한다.

    공개 함수인 이유: API 응답도 같은 각주를 실어야 하는데 치환을 각자
    구현하면 표시가 갈라진다. 0건일 때 전제를 밝히는 문장이라, 갈라지면
    한쪽 사용자만 '안전'으로 오독하게 된다.

    `str.format` 대신 replace 를 쓰는 이유: 각주 본문에 중괄호가 들어가는
    날 format 은 예외를 던지고, 각주 하나 때문에 답변 전체가 죽는다.
    """
    return text.replace("{as_of}", _fmt(derivers.as_of().isoformat()))


def _trace(ans: Answer) -> str:
    """어떤 경로로 답했는지. 답을 검토하려면 이게 있어야 한다."""
    d = ans.decision
    if d is None:
        return "> 라우팅 실패"
    bits = [f"템플릿 `{d.template}`",
            f"라우터 {d.source}",
            f"확신 {d.confidence}"]
    if ans.entity_uri:
        bits.append(f"개체 `{ans.entity_uri}` "
                    f"(질문 표기 '{d.entity_alias}' -> '{ans.matched_on}')")
    return "> " + " / ".join(bits)


def render_answer(ans: Answer) -> str:
    """단일 질문의 답변을 마크다운으로."""
    parts = [f"### Q. {ans.question}\n", _trace(ans) + "\n"]

    if not ans.ok:
        # 실패 종류마다 사용자가 해야 할 일이 다르다. 하나로 뭉쳐 '답변할 수
        # 없다'만 내보내면, 영원히 안 되는 것(권고)과 지금 안 되는 것(템플릿
        # 없음)과 이름을 못 찾은 것이 구분되지 않는다.
        if ans.failure.kind == "advisory":
            parts.append(
                f"**답하지 않는다**: {ans.failure.detail}\n\n"
                "_대신 이렇게 물어보면 답할 수 있다: 어느 항차가 걸리는지, "
                "얼마나 지연되는지, 어느 화물·수요지가 영향받는지, "
                "약관상 어떤 조항이 걸리는지, **이미 파악된 사건이 앞으로 "
                "어느 항차에 닿는지**._\n")
        elif ans.failure.kind == "irrelevant":
            parts.append(
                f"**다룰 수 없는 질문이다**: {ans.failure.detail}\n")
        elif ans.failure.kind == "unsupported":
            parts.append(
                f"**아직 답할 수 없다**: {ans.failure.detail}\n\n"
                "_이 질문은 `eval/unsupported_questions.jsonl` 에 쌓여 다음 "
                "템플릿 후보가 된다. 지금 답할 수 있는 유형은 `/help` 참조._\n")
        else:
            parts.append(
                f"**답변할 수 없다** ({ans.failure.kind}): {ans.failure.detail}\n\n"
                "_추측으로 채우지 않는다. 미매칭은 `eval/unmatched_alias.jsonl` 에 "
                "쌓여 온톨로지 확장 대상이 된다._\n")
        return "\n".join(parts)

    tpl = TEMPLATES[ans.decision.template]
    if not ans.rows:
        parts.append(
            f"조회는 성공했고 **결과가 0건**이다 ({tpl.title}). "
            "매칭 실패가 아니라 조건을 만족하는 개체가 실제로 없다는 뜻이다.\n")
        # 0건일 때야말로 전제를 밝혀야 한다. 향후 전망이 0건인 것을 '앞으로
        # 아무 문제 없다'로 읽으면, 계산하지 않은 것(미발생 사건)을 계산해서
        # 없다고 답한 것으로 오해하게 된다.
        if tpl.note:
            parts.append("_" + note_text(tpl.note) + "_\n")
        return "\n".join(parts)

    # 확신이 낮은 라우팅은 결과 위에 먼저 알린다. 표 아래에 각주로 달면
    # 사용자는 표를 먼저 읽고 답으로 받아들인 뒤에야 경고를 본다.
    # 범위 밖 질문이 '사건 목록'으로 조용히 답해지는 것이 이 시스템에서
    # 가장 위험한 실패 방식이다 — 틀린 답이 아니라 '엉뚱한 질문에 대한
    # 맞는 답'이라 검증을 통과해 버린다.
    if ans.decision.confidence == "low":
        parts.append(
            "⚠ **이 질문을 제대로 알아듣지 못했다.** 아래는 가장 가까워 보이는 "
            f"항목(`{ans.decision.template}`)을 조회한 결과이며, 질문에 대한 "
            "답이 아닐 수 있다. 다루는 범위는 `/help` 로 확인할 수 있다.\n")

    parts.append(f"{tpl.title} — **{len(ans.rows)}건**\n")
    parts.append(_table(tpl.output_columns, ans.rows) + "\n")

    # 지연은 계산된 하한선이지 관측값이 아니다. 이 문장을 빼면 표의 숫자가
    # 예보처럼 읽힌다 — 그러면 서술 계층이 판정을 넘어 예측을 하는 셈이 된다.
    if any(r.get("delayHours") is not None for r in ans.rows):
        parts.append(
            "_최소 지연은 '사건 창이 끝나는 즉시 통과한다'는 가정에서 나온 "
            "**하한선**이다. 대기 순번·적체·재급유로 실제 지연은 더 커질 수 "
            "있으며, 더 작아질 수는 없다._\n")

    # 약관 조항은 인용이지 법적 판단이 아니다. 경계를 답변 안에 명시한다.
    if any(r.get("clauseRef") for r in ans.rows):
        parts.append(
            "_해당 조항의 열거 사유에 들어맞는다는 사실까지만 제시한다. "
            "실제 책임·면책 여부는 계약 전문과 준거법에 따른 법률 판단이며 "
            "이 시스템의 범위 밖이다._\n")

    # 템플릿이 선언한 전제(계산에 들어가지 않은 것)를 밝힌다.
    if tpl.note:
        parts.append("_" + note_text(tpl.note) + "_\n")

    # E5 취지: 수치에 확정/추정 구분이 붙어 있는지 밝힌다.
    levels = sorted({str(r.get("certainty")) for r in ans.rows
                     if r.get("certainty")})
    if levels:
        parts.append(f"_확신 수준: {', '.join(levels)}. "
                     "추정치는 공개 데이터 기반이다._\n")
    return "\n".join(parts)


def render_session(answers: list[Answer], title: str = "질의응답 세션") -> str:
    """여러 질문의 답변을 하나의 문서로."""
    ok = sum(1 for a in answers if a.ok)
    head = [f"# {title}\n",
            f"질문 {len(answers)}건 / 응답 성공 {ok}건 / 실패 {len(answers) - ok}건\n",
            "> 합성 데이터 기반이다. 실제 운항 판단에 쓰지 않는다.",
            "> 대응 권고(대체 항만·우회 등)는 서비스 범위 밖이라 포함하지 않는다.\n"]
    return "\n".join(head) + "\n---\n\n" + "\n\n---\n\n".join(
        render_answer(a) for a in answers)
