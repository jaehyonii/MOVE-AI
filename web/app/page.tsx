"use client";

/**
 * MOVE Insight — 교란 진단 워크스페이스
 *
 * 이 화면은 **판정하지 않는다.** 모든 수치는 chatbot API 가 준 행에서만 오고,
 * 여기서 하는 일은 행을 표로 옮기고 어느 템플릿·어느 개체로 답했는지 밝히는
 * 것뿐이다(백엔드 `reporter/answer.py` 와 같은 규칙이다).
 *
 * 조건 분기로 위험도를 매기거나 "따라서 ○○해야 한다"를 쓰는 코드가 여기
 * 생기면, 판정과 권고가 표현 계층으로 새어나온 것이다.
 *
 * ## 목업에서 걷어낸 것과 그 이유
 *
 * 종합 위기 지수(86/100), 신뢰도 백분율(92%), ETA 영향 범위(+3~6일),
 * "즉시 검토 필요" 문구를 없앴다. 백엔드가 그 값을 만들지 않기 때문이다 —
 * 지연은 하한선만 내고, 확신은 confirmed/estimated 두 값이며, 위험 점수는
 * 원칙적으로 산출하지 않는다. 화면에 남겨두면 프런트가 지어내야 하고,
 * 그 순간 "판정은 온톨로지가 한다"가 깨진다.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AskResponse } from "@/lib/chatbot";

type EventRow = Record<string, string | null>;

type Message = {
  id: string;
  role: "assistant" | "user";
  text?: string;
  answer?: AskResponse;
  time: string;
};

const NA = "-";

// 컬럼명 -> 한국어. 백엔드 reporter/answer.py 의 COLUMN_LABELS 와 같은 표다.
// 한쪽만 바뀌면 같은 데이터가 화면마다 다른 이름으로 보인다.
const COLUMN_LABELS: Record<string, string> = {
  voyageId: "항차", vesselName: "선박", chokeName: "요충지",
  eventLabel: "사건", etd: "구간 출항(ETD)", transitTime: "통과 예상",
  unitsTotal: "적재 대수(합)", seq: "기항 순번", portName: "기항 항만",
  eta: "입항 예정", cargoType: "화물", units: "대수",
  destName: "최종 수요지", certainty: "확신 수준", headline: "표제",
  sourceName: "출처", sourceTier: "신뢰 등급", publishedAt: "게재 시각",
  articleUrl: "원문", evidenceQuote: "근거 발췌", sourceCount: "독립 출처",
  verificationState: "검증 상태",
  observedType: "관측 유형", targetName: "영향 지점",
  eventStart: "시작", eventEnd: "종료", eventStatus: "상태",
  clusterLabel: "클러스터", lifecycleState: "수명주기",
  propType: "전파 유형", routeLabel: "항로", laneName: "트레이드레인",
  locode: "LOCODE", delayHours: "최소 지연(h)", revisedEta: "수정 입항 예정",
  issue: "발생 문제", clauseRef: "약관 조항", clauseTitle: "조항 제목",
  clauseEffect: "계약상 효과", clauseText: "원문 발췌",
  // --- v0.4 템플릿 ---
  maxDraft: "항만 최대 흘수", designDraft: "설계 흘수", loa: "선장(m)",
  beam: "선폭(m)", airDraft: "수면상 높이(m)", ceuCapacity: "적재 능력(CEU)",
  fit: "제약 판정", cpMaxDraft: "통항 최대 흘수", cpMaxBeam: "통항 최대 선폭",
  cpMaxAirDraft: "통항 최대 높이",
  categoryName: "화물 범주", required: "요구 도착일", bufferDays: "여유(일)",
  zoneName: "규제 권역", regName: "규제", effectiveFrom: "발효일",
  regulationScope: "적용 범위",
  terminalName: "터미널", slotStart: "슬롯 시작", slotEnd: "슬롯 종료",
  slotAvailable: "가용", intervalDays: "슬롯 간격(일)",
  avgDwellHours: "평균 체류(h)",
  customerName: "고객사", lotId: "선적 건", lotUnits: "선적 대수",
  notificationStatus: "통지 상태", draftedAt: "초안 작성",
  sentAt: "발송", approvedBy: "승인자",
  actualEta: "실제 입항", actualEtd: "실제 출항",
  etaDiffHours: "입항 편차(h)", etdDiffHours: "출항 편차(h)",
  exposureLevel: "노출 등급", assessedAt: "판정 시각",
  predictedDelayDays: "예측 지연(일)", actualDelayDays: "실제 지연(일)",
  assessmentOutcome: "판정 결과",
};

function fmt(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return NA;
  let s = String(value);
  if (s.includes("#")) s = s.split("#").pop() as string;
  if (s.includes("T") && s.length >= 16 && /^\d{4}/.test(s)) {
    return s.replace("T", " ").slice(0, 16);
  }
  return s;
}

type EvidenceCard = {
  badge: string;
  title: string;
  details: string[];
  quote?: string;
  url?: string;
};

const EVIDENCE_TITLE_KEYS = [
  "headline", "clauseTitle", "eventLabel", "voyageId", "routeLabel",
  "portName", "destName", "cargoType", "targetName", "chokeName",
];

const EVIDENCE_DETAIL_KEYS = [
  "sourceName", "publishedAt", "sourceTier", "vesselName", "chokeName",
  "cargoType", "units", "destName", "portName", "clauseRef", "certainty",
];

function evidenceValue(key: string, value: string | null): string {
  if (key === "certainty") {
    return ({ confirmed: "확인됨", estimated: "추정", inferred: "추론" } as Record<string, string>)[String(value)]
      ?? fmt(value);
  }
  if (key === "sourceTier") return `${fmt(value)}등급`;
  return fmt(value);
}

function evidenceCards(answer: AskResponse): EvidenceCard[] {
  if (answer.evidence?.length) {
    return answer.evidence.slice(0, 3).map((item) => ({
      badge: item.sourceTier === "1" ? "공식" : "기사",
      title: item.headline,
      details: [item.sourceName, fmt(item.publishedAt), `${item.sourceTier}등급 출처`],
      quote: item.evidenceQuote ?? undefined,
      url: item.articleUrl ?? undefined,
    }));
  }
  return answer.rows.slice(0, 3).map((row, index) => {
    const titleKey = EVIDENCE_TITLE_KEYS.find((key) => row[key]);
    const details = EVIDENCE_DETAIL_KEYS
      .filter((key) => key !== titleKey && row[key])
      .slice(0, 3)
      .map((key) => `${COLUMN_LABELS[key] ?? key} ${evidenceValue(key, row[key])}`);

    return {
      badge: row.headline ? "기사" : row.clauseRef ? "약관" : "데이터",
      title: titleKey ? fmt(row[titleKey]) : `확인된 근거 ${index + 1}`,
      details,
      quote: row.evidenceQuote ?? undefined,
      url: row.articleUrl ?? undefined,
    };
  });
}

function evidencePath(answer: AskResponse): string[] {
  const row = answer.rows[0];
  if (!row) return [];

  const values = [
    answer.decision?.entity_alias,
    row.targetName ?? row.chokeName,
    row.voyageId ?? row.routeLabel,
    row.cargoType ?? row.portName,
    row.destName,
  ].filter((value): value is string => Boolean(value));

  return Array.from(new Set(values.map((value) => fmt(value)))).slice(0, 5);
}

/**
 * 백엔드 문구의 `**강조**` 를 굵게 렌더한다.
 *
 * `failure.detail` 과 `note` 는 CLI 에서 마크다운으로 읽히도록 쓰인 문장이라
 * 강조 표기가 들어 있다. 그대로 내보내면 화면에 별표가 보인다. 문구를
 * 백엔드에서 걷어내지 않는 이유는, 강조된 자리가 바로 오독하면 안 되는
 * 부분(하한선, '이미 확인된 사건')이기 때문이다 — 표시를 잃는 쪽이 손해다.
 */
function Emphasized({ text }: { text: string }) {
  return (
    <>
      {text.split(/\*\*(.+?)\*\*/g).map((part, i) =>
        i % 2 === 1 ? <strong key={i}>{part}</strong> : part,
      )}
    </>
  );
}

function now(): string {
  return new Date().toLocaleTimeString("ko-KR", {
    hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

/** 선택한 사건에 맞춘 질문 제안. 템플릿이 실제로 답하는 형태만 넣는다. */
function suggestionsFor(label: string | null): string[] {
  if (!label) return ["지금 무슨 일이 벌어지고 있어?", "우리 배들 앞으로 무슨 문제 생길 수 있어?"];
  return [
    `${label} 때문에 우리 배 얼마나 늦어?`,
    `${label} 영향이 어디까지 가?`,
    `${label}이면 계약상 어떤 조항이 걸려?`,
    "우리 배들 앞으로 무슨 문제 생길 수 있어?",
  ];
}

function ResultTable({ columns, rows }: { columns: string[]; rows: EventRow[] }) {
  return (
    <div className="result-scroll">
      <table className="result-table">
        <thead>
          <tr>{columns.map((c) => <th key={c}>{COLUMN_LABELS[c] ?? c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>{columns.map((c) => <td key={c}>{fmt(r[c])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AnswerBody({ answer }: { answer: AskResponse }) {
  const d = answer.decision;

  if (!answer.ok && answer.failure) {
    // 실패 종류마다 사용자가 해야 할 일이 다르다. 하나로 뭉쳐 '답변할 수 없다'만
    // 내보내면 영원히 안 되는 것(권고)과 지금 안 되는 것(템플릿 없음)과 이름을
    // 못 찾은 것이 구분되지 않는다.
    const { kind, detail } = answer.failure;
    const heading =
      kind === "advisory" ? "답하지 않는다"
        : kind === "irrelevant" ? "다룰 수 없는 질문이다"
          : kind === "unsupported" ? "아직 답할 수 없다"
            : "답변할 수 없다";
    return (
      <div className={`answer-failure kind-${kind}`}>
        <strong>{heading}</strong>
        <p><Emphasized text={detail} /></p>
        {kind === "advisory" && (
          <p className="failure-hint">
            대신 이렇게 물어보면 답할 수 있다: 어느 항차가 걸리는지, 얼마나
            지연되는지, 어느 화물·수요지가 영향받는지, 약관상 어떤 조항이
            걸리는지, 이미 파악된 사건이 앞으로 어느 항차에 닿는지.
          </p>
        )}
        {(kind === "unmatched" || kind === "entity_missing") && (
          <p className="failure-hint">
            추측으로 채우지 않는다. 미매칭은 커버리지 로그에 쌓여 온톨로지 확장
            대상이 된다.
          </p>
        )}
      </div>
    );
  }

  return (
    <>
      {/* 확신이 낮으면 결과 '위에' 먼저 알린다. 아래 각주로 달면 사용자는 표를
          먼저 읽고 답으로 받아들인 뒤에야 경고를 본다. */}
      {d?.confidence === "low" && (
        <div className="scope-warning">
          ⚠ 이 질문을 제대로 알아듣지 못했다. 아래는 가장 가까워 보이는 항목
          (<code>{d.template}</code>)을 조회한 결과이며, 질문에 대한 답이 아닐 수 있다.
        </div>
      )}

      {answer.row_count === 0 ? (
        <p>
          조회는 성공했고 <strong>결과가 0건</strong>이다
          {d ? ` (${d.template_title})` : ""}. 매칭 실패가 아니라 조건을 만족하는
          개체가 실제로 없다는 뜻이다.
        </p>
      ) : (
        <>
          <p className="answer-lead">
            {d?.template_title} — <strong>{answer.row_count}건</strong>
          </p>
          <ResultTable columns={answer.columns} rows={answer.rows} />
        </>
      )}

      {/* 지연은 계산된 하한선이지 관측값이 아니다. 이 문장을 빼면 표의 숫자가
          예보처럼 읽힌다. */}
      {answer.rows.some((r) => r.delayHours != null) && (
        <p className="answer-note">
          최소 지연은 &lsquo;사건 창이 끝나는 즉시 통과한다&rsquo;는 가정에서 나온{" "}
          <strong>하한선</strong>이다. 대기 순번·적체·재급유로 실제 지연은 더 커질
          수 있으며, 더 작아질 수는 없다.
        </p>
      )}

      {answer.rows.some((r) => r.clauseRef) && (
        <p className="answer-note">
          해당 조항의 열거 사유에 들어맞는다는 사실까지만 제시한다. 실제 책임·면책
          여부는 계약 전문과 준거법에 따른 법률 판단이며 이 시스템의 범위 밖이다.
        </p>
      )}

      {/* 템플릿이 선언한 전제. 0건일 때야말로 이게 있어야 한다. */}
      {answer.note && (
        <p className="answer-note"><Emphasized text={answer.note} /></p>
      )}
    </>
  );
}

export default function Home() {
  const [events, setEvents] = useState<EventRow[]>([]);
  const [eventsLoading, setEventsLoading] = useState(true);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [messagesByEvent, setMessagesByEvent] = useState<Record<string, Message[]>>({});
  const [draft, setDraft] = useState("");
  const [isTyping, setIsTyping] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [mobileProjectsOpen, setMobileProjectsOpen] = useState(false);
  const [isMobile, setIsMobile] = useState(false);
  const chatEndRef = useRef<HTMLDivElement>(null);
  const reportDialogRef = useRef<HTMLDivElement>(null);
  const reportCloseRef = useRef<HTMLButtonElement>(null);
  const reportTriggerRef = useRef<HTMLElement>(null);
  const mobileMenuButtonRef = useRef<HTMLButtonElement>(null);
  const mobileSidebarRef = useRef<HTMLElement>(null);

  const openReport = useCallback(() => {
    reportTriggerRef.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    setReportOpen(true);
  }, []);
  const closeReport = useCallback(() => setReportOpen(false), []);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/events")
      .then(async (r) => {
        const body = await r.json().catch(() => null);
        if (!r.ok) {
          throw new Error(body?.error ?? "사건 목록을 불러오지 못했습니다.");
        }
        return body as EventRow[];
      })
      .then((rows) => {
        if (cancelled) return;
        setEvents(rows);
        setActiveId(rows[0] ? String(rows[0].eventLabel) : null);
      })
      .catch(() => {
        if (!cancelled) {
          setLoadError("사건 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.");
        }
      })
      .finally(() => {
        if (!cancelled) setEventsLoading(false);
      });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 780px)");
    const sync = () => {
      setIsMobile(media.matches);
      if (!media.matches) setMobileProjectsOpen(false);
    };
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);

  useEffect(() => {
    if (!mobileProjectsOpen) return;

    const previouslyFocused = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const menuButton = mobileMenuButtonRef.current;
    mobileSidebarRef.current
      ?.querySelector<HTMLElement>("button:not([disabled])")
      ?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileProjectsOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (previouslyFocused === menuButton) {
        menuButton?.focus();
      }
    };
  }, [mobileProjectsOpen]);

  useEffect(() => {
    if (!reportOpen) return;

    const previouslyFocused = reportTriggerRef.current;
    const dialog = reportDialogRef.current;
    reportCloseRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeReport();
        return;
      }
      if (event.key !== "Tab" || !dialog) return;

      const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ));
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!first || !last) return;

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      } else if (!dialog.contains(document.activeElement)) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previouslyFocused?.focus();
      reportTriggerRef.current = null;
    };
  }, [reportOpen, closeReport]);

  const activeEvent = useMemo(
    () => events.find((e) => String(e.eventLabel) === activeId) ?? null,
    [events, activeId],
  );
  const isVerifiedNews = activeEvent?.verificationState === "verified";
  const key = activeId ?? "__none__";
  const activeMessages = useMemo(
    () => messagesByEvent[key] ?? [], [messagesByEvent, key],
  );

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeMessages.length, isTyping]);

  const send = useCallback(async (text: string) => {
    const question = text.trim();
    if (!question || isTyping) return;

    const stamp = `${key}-${activeMessages.length + 1}`;
    setMessagesByEvent((cur) => ({
      ...cur,
      [key]: [...(cur[key] ?? []),
      { id: `u-${stamp}`, role: "user", text: question, time: now() }],
    }));
    setDraft("");
    setIsTyping(true);

    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body.error ?? "진단 서비스에 연결하지 못했습니다.");
      }
      setMessagesByEvent((cur) => ({
        ...cur,
        [key]: [...(cur[key] ?? []),
        { id: `a-${stamp}`, role: "assistant", answer: body as AskResponse, time: now() }],
      }));
    } catch {
      // 빈 결과로 바꾸지 않는다. 사용자가 그걸 '영향 없음'으로 읽는다.
      setMessagesByEvent((cur) => ({
        ...cur,
        [key]: [...(cur[key] ?? []), {
          id: `a-${stamp}`, role: "assistant", time: now(),
          text: "진단 서비스에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.",
        }],
      }));
    } finally {
      setIsTyping(false);
    }
  }, [isTyping, key, activeMessages.length]);

  const answers = activeMessages
    .filter((m) => m.role === "assistant" && m.answer?.ok)
    .map((m) => m.answer as AskResponse);
  const lastAnswer = answers[answers.length - 1] ?? null;
  const lastEvidenceCards = lastAnswer ? evidenceCards(lastAnswer) : [];
  const lastEvidencePath = lastAnswer ? evidencePath(lastAnswer) : [];
  const lastEvidenceCount = lastAnswer
    ? (lastAnswer.evidence?.length || lastAnswer.row_count)
    : 0;

  return (
    <>
    <main
      className="app-shell"
      inert={reportOpen ? true : undefined}
    >
      <header className="topbar">
        <div className="brand-group">
          <button
            ref={mobileMenuButtonRef}
            className="mobile-projects-button"
            onClick={() => setMobileProjectsOpen((o) => !o)}
            aria-label="사건 목록 열기"
            aria-controls="project-sidebar"
            aria-expanded={mobileProjectsOpen}
          >
            ☰
          </button>
          <div className="brand-mark" aria-hidden="true"><span /><span /><span /></div>
          <div>
            <div className="brand-name">MOVE INSIGHT</div>
            <div className="brand-caption">Global Logistics Risk Copilot</div>
          </div>
        </div>

        <div className="topbar-actions">
          <div className="connection-state">
            <i /> {eventsLoading
              ? "사건 불러오는 중"
              : loadError
                ? "온톨로지 연결 실패"
                : `사건 ${events.length}건 연결됨`}
          </div>
          <button
            className="report-primary"
            onClick={openReport}
            disabled={!lastAnswer}
          >
            <span>▤</span> 보고서 생성
          </button>
          <div className="profile" aria-label="사용자 프로필">JW</div>
        </div>
      </header>

      <div className="workspace">
        {mobileProjectsOpen && (
          <button
            className="sidebar-backdrop"
            onClick={() => setMobileProjectsOpen(false)}
            aria-label="사건 목록 닫기"
          />
        )}
        <aside
          id="project-sidebar"
          ref={mobileSidebarRef}
          className={`project-sidebar ${mobileProjectsOpen ? "is-open" : ""}`}
          aria-hidden={isMobile && !mobileProjectsOpen ? true : undefined}
          inert={isMobile && !mobileProjectsOpen ? true : undefined}
        >
          <div className="sidebar-heading">
            <div>
              <span className="eyebrow">위기 워크스페이스</span>
              <h2>파악된 사건</h2>
            </div>
          </div>

          <div className="project-list">
            {loadError && <div className="sidebar-error">{loadError}</div>}
            {eventsLoading && (
              <div className="sidebar-error">사건을 불러오는 중…</div>
            )}
            {!eventsLoading && !loadError && events.length === 0 && (
              <div className="sidebar-error">현재 파악된 사건이 없습니다.</div>
            )}
            {events.map((e) => {
              const label = String(e.eventLabel);
              return (
                <div className="project-card-entry" key={e.eventUri ?? label}>
                  <button
                    className={`project-card ${label === activeId ? "active" : ""}`}
                    onClick={() => { setActiveId(label); setMobileProjectsOpen(false); }}
                  >
                    <span className="status-dot" />
                    <span className="project-card-copy">
                      <strong>{label}</strong>
                      <small>{fmt(e.sourceName ?? e.observedType)}</small>
                    </span>
                    <span className="project-card-meta">
                      <b>{e.sourceCount ? `${e.sourceCount}개 출처` : "데모"}</b>
                      <small>{fmt(e.publishedAt ?? e.eventStart).slice(0, 10)}</small>
                    </span>
                  </button>
                  {e.articleUrl && (
                    <a
                      className="project-source-link"
                      href={e.articleUrl}
                      target="_blank"
                      rel="noreferrer"
                      aria-label={`${label} 원문 기사 열기`}
                    >원문 보기 ↗</a>
                  )}
                </div>
              );
            })}
          </div>

          <div className="sidebar-footer">
            <span>운영 모드에서는 검증된 뉴스만 표시</span>
            <small>운항·화물 데이터는 합성이며 실제 운항 판단에 쓰지 않는다.</small>
          </div>
        </aside>

        <section className="chat-panel">
          <div className="chat-heading">
            <div>
              <div className="title-line">
                <h1>{activeEvent ? String(activeEvent.eventLabel) : "교란 진단"}</h1>
                {activeEvent?.eventStatus && (
                  <span className="risk-pill">{fmt(activeEvent.eventStatus)}</span>
                )}
              </div>
              <p>
                {activeEvent ? fmt(activeEvent.targetName) : "사건을 선택하세요"}
                <span> · </span>
                {activeEvent
                  ? `${fmt(activeEvent.eventStart)} ~ ${fmt(activeEvent.eventEnd)}`
                  : ""}
              </p>
            </div>
          </div>

          <div className="chat-scroll">
            {activeEvent && (
              <article className="event-context">
                <div className="context-icon" aria-hidden="true">⚠</div>
                <div className="context-main">
                  <div className="context-kicker">사건 개요 · 그래프 조회 결과</div>
                  <h3>{String(activeEvent.eventLabel)}</h3>
                  <div className="event-facts">
                    <span><small>관측 유형</small>{fmt(activeEvent.observedType)}</span>
                    <span><small>영향 지점</small>{fmt(activeEvent.targetName)}</span>
                    <span><small>사건 창</small>
                      {fmt(activeEvent.eventStart)} ~ {fmt(activeEvent.eventEnd)}
                    </span>
                  </div>
                  {activeEvent.sourceName && (
                    <div className="event-source">
                      <span>
                        <strong>{isVerifiedNews ? "출처 검증 완료" : "데모 사건"}</strong>
                        {` · ${fmt(activeEvent.sourceName)}`}
                        {activeEvent.sourceCount && ` · 독립 출처 ${activeEvent.sourceCount}개`}
                        {activeEvent.publishedAt && ` · ${fmt(activeEvent.publishedAt)}`}
                      </span>
                      {activeEvent.articleUrl && (
                        <a href={activeEvent.articleUrl} target="_blank" rel="noreferrer">
                          원문 기사 보기 ↗
                        </a>
                      )}
                    </div>
                  )}
                </div>
              </article>
            )}

            <div className="conversation-label"><span /> 분석 대화 <span /></div>

            <div className="messages" aria-live="polite">
              {activeMessages.map((m) => (
                <article key={m.id} className={`message-row ${m.role}`}>
                  {m.role === "assistant" && <div className="assistant-avatar">M</div>}
                  <div className="message-wrap">
                    <div className="message-meta">
                      <strong>{m.role === "assistant" ? "MOVE Insight" : "나"}</strong>
                      <span>{m.time}</span>
                    </div>
                    <div className="message-bubble">
                      {m.text && <p>{m.text}</p>}
                      {m.answer && <AnswerBody answer={m.answer} />}
                      {/* 어떤 경로로 답했는지. 답을 검토하려면 이게 있어야 한다. */}
                      {m.answer?.decision && (
                        <div className="trace-note">
                          템플릿 <code>{m.answer.decision.template}</code> ·
                          라우터 {m.answer.decision.source} ·
                          확신 {m.answer.decision.confidence}
                          {m.answer.entity_uri && <> · 개체 <code>{m.answer.entity_uri}</code></>}
                          {m.answer.decision.fallback_reason && (
                            <> · 폴백: {m.answer.decision.fallback_reason.slice(0, 80)}</>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                </article>
              ))}

              {isTyping && (
                <article className="message-row assistant">
                  <div className="assistant-avatar">M</div>
                  <div className="typing-bubble"><span /><span /><span /></div>
                </article>
              )}
              <div ref={chatEndRef} />
            </div>
          </div>

          <div className="composer-area">
            <div className="suggestions">
              {suggestionsFor(activeEvent ? String(activeEvent.eventLabel) : null).map((q) => (
                <button key={q} onClick={() => send(q)} disabled={isTyping}>{q}</button>
              ))}
            </div>
            <div className="composer">
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    send(draft);
                  }
                }}
                placeholder="이 사건의 영향을 물어보세요…"
                rows={1}
                aria-label="질문 입력"
              />
              <div className="composer-actions">
                <span>온톨로지 조회 기반 · Shift + Enter로 줄바꿈</span>
                <button
                  onClick={() => send(draft)}
                  disabled={!draft.trim() || isTyping}
                  aria-label="질문 전송"
                >↑</button>
              </div>
            </div>
          </div>
        </section>

        <aside className="insight-panel">
          <div className="insight-heading">
            <span className="eyebrow">ANSWER EVIDENCE</span>
            <h2>답변 근거</h2>
          </div>

          {!lastAnswer ? (
            <p className="panel-empty">
              질문을 하면 답변에 사용된 데이터와 영향 연결 경로가 여기에 정리됩니다.
            </p>
          ) : (
            <>
              <section className={`evidence-status ${lastEvidenceCount === 0 ? "is-empty" : ""}`}>
                <div className="evidence-status-icon" aria-hidden="true">
                  {lastEvidenceCount > 0 ? "✓" : "!"}
                </div>
                <div>
                  <strong>
                    {lastEvidenceCount > 0
                      ? `${isVerifiedNews ? "검증된" : "데모"} 근거 ${lastEvidenceCount}건`
                      : "직접 근거를 찾지 못했습니다"}
                  </strong>
                  <p>{lastAnswer.decision?.template_title ?? "답변 근거 조회"}</p>
                </div>
              </section>

              {lastEvidenceCount > 0 ? (
                <>
                  <section className="insight-section">
                    <div className="section-title">
                      <h3>{isVerifiedNews ? "검증된 뉴스 근거" : "데모 근거"}</h3>
                      <span>최대 3건 표시</span>
                    </div>
                    <div className="evidence-list">
                      {lastEvidenceCards.map((item, index) => (
                        <article className="evidence-card" key={`${item.title}-${index}`}>
                          <div className="evidence-card-heading">
                            <span>{item.badge}</span>
                            <small>{String(index + 1).padStart(2, "0")}</small>
                          </div>
                          <strong>{item.title}</strong>
                          {item.details.length > 0 && <p>{item.details.join(" · ")}</p>}
                          {item.quote && <blockquote>“{item.quote}”</blockquote>}
                          {item.url && (
                            <a href={item.url} target="_blank" rel="noreferrer">
                              원문 확인 ↗
                            </a>
                          )}
                        </article>
                      ))}
                    </div>
                    {lastEvidenceCount > 3 && (
                      <p className="evidence-more">나머지 {lastEvidenceCount - 3}건은 답변과 보고서에서 확인할 수 있습니다.</p>
                    )}
                  </section>

                  {lastEvidencePath.length > 1 && (
                    <section className="insight-section">
                      <div className="section-title"><h3>영향 연결 경로</h3></div>
                      <div className="evidence-path">
                        {lastEvidencePath.map((value, index) => (
                          <div key={`${value}-${index}`}>
                            <span>{value}</span>
                            {index < lastEvidencePath.length - 1 && <i aria-hidden="true">↓</i>}
                          </div>
                        ))}
                      </div>
                    </section>
                  )}
                  {lastAnswer.row_count === 0 && (
                    <div className="evidence-caution evidence-caution-inline">
                      <strong>사건 근거는 확인됐지만 영향 경로 결과는 0건입니다.</strong>
                      <p>영향이 없다는 뜻이 아니라 현재 운항 그래프와 연결된 결과가 없다는 뜻입니다.</p>
                    </div>
                  )}
                </>
              ) : (
                <section className="insight-section">
                  <div className="section-title"><h3>이 결과의 의미</h3></div>
                  <div className="evidence-caution">
                    <strong>영향이 없다는 뜻은 아닙니다.</strong>
                    <p>
                      현재 온톨로지에 연결된 데이터에서 해당 경로를 확인하지 못했다는 뜻입니다.
                      추가 뉴스와 운항 데이터 확인이 필요합니다.
                    </p>
                  </div>
                </section>
              )}

              {lastAnswer.note && (
                <section className="insight-section">
                  <div className="section-title"><h3>판단 전 확인할 점</h3></div>
                  <p className="panel-note"><Emphasized text={lastAnswer.note} /></p>
                </section>
              )}
            </>
          )}

          <button
            className="report-secondary"
            onClick={openReport}
            disabled={!lastAnswer}
          >
            <span>▤</span>
            <div>
              <strong>이 답변으로 보고서 만들기</strong>
              <small>근거와 주의사항 포함 · PDF 저장</small>
            </div>
            <b>→</b>
          </button>
        </aside>
      </div>
    </main>

      {reportOpen && activeEvent && (
        <div
          ref={reportDialogRef}
          className="report-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="report-dialog-title"
          tabIndex={-1}
        >
          <div className="report-toolbar">
            <div>
              <strong id="report-dialog-title">물류 리스크 영향 분석 보고서</strong>
              <span>미리보기 · {String(activeEvent.eventLabel)}</span>
            </div>
            <div>
              <button ref={reportCloseRef} onClick={closeReport}>닫기</button>
              <button className="print-button" onClick={() => window.print()}>↓ PDF 저장</button>
            </div>
          </div>

          <article className="report-page">
            <header className="report-cover">
              <div className="report-brand">
                <div className="brand-mark report-mark" aria-hidden="true">
                  <span /><span /><span />
                </div>
                <strong>MOVE INSIGHT</strong>
              </div>
              <div className="report-classification">대내 검토용 · AI 초안</div>
              <p>GLOBAL LOGISTICS RISK INTELLIGENCE</p>
              <h1>{String(activeEvent.eventLabel)} 영향 분석</h1>
              <div className="report-meta-row">
                <div><span>영향 지점</span><strong>{fmt(activeEvent.targetName)}</strong></div>
                <div><span>사건 창</span>
                  <strong>{fmt(activeEvent.eventStart)} ~ {fmt(activeEvent.eventEnd)}</strong>
                </div>
                <div><span>관측 유형</span><strong>{fmt(activeEvent.observedType)}</strong></div>
              </div>
            </header>

            <section className="report-section">
              <div className="report-section-number">01</div>
              <div className="report-section-body">
                <h2>조회 결과</h2>
                {answers.length === 0 && <p>아직 조회한 항목이 없습니다.</p>}
                {answers.map((a, i) => (
                  <div className="report-answer" key={i}>
                    <h3>{a.decision?.template_title} — {a.row_count}건</h3>
                    {a.row_count > 0 && <ResultTable columns={a.columns} rows={a.rows} />}
                    {a.evidence?.length > 0 && (
                      <div className="report-evidence-list">
                        {a.evidence.slice(0, 5).map((source, sourceIndex) => (
                          <div key={`${source.headline}-${sourceIndex}`}>
                            <span>{source.sourceTier === "1" ? "공식" : "기사"}</span>
                            <div>
                              <strong>{source.headline}</strong>
                              <small>{source.sourceName} · {fmt(source.publishedAt)}</small>
                              {source.articleUrl && <p>{source.articleUrl}</p>}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                    {a.note && <p className="answer-note"><Emphasized text={a.note} /></p>}
                  </div>
                ))}
                <div className="report-callout">
                  <span>중요</span>
                  <p>
                    본 문서는 권고가 아니라 현재 그래프상 조회 결과입니다. 지연은
                    사건 창 종료 즉시 통과를 가정한 하한선이며 실제 지연은 더 클 수
                    있습니다. 대체 항만·우회 같은 대응 방안은 이 시스템의 범위
                    밖입니다.
                  </p>
                </div>
              </div>
            </section>

            <footer className="report-footer">
              <div>
                <strong>MOVE INSIGHT</strong>
                <span>Evidence-backed logistics intelligence</span>
              </div>
              <p>
                {isVerifiedNews
                  ? "뉴스 사건은 교차검증된 출처를 사용합니다. "
                  : "현재 사건은 화면 검증용 데모 데이터입니다. "}
                운항·화물 정보는 합성 데이터이므로
                외부 전달 전 원문과 수치를 다시 확인하세요.
              </p>
              <span>조회 {answers.length}건</span>
            </footer>
          </article>
        </div>
      )}
    </>
  );
}
