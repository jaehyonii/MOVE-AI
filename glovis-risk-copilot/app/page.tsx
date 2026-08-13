"use client";

import { useEffect, useMemo, useRef, useState } from "react";

type Source = {
  name: string;
  detail: string;
  tier: "1차" | "2차";
};

type Message = {
  id: string;
  role: "assistant" | "user";
  paragraphs: string[];
  bullets?: string[];
  sources?: Source[];
  confidence?: string;
  time: string;
};

type Project = {
  id: string;
  shortName: string;
  title: string;
  category: string;
  status: "긴급" | "주의" | "모니터링";
  risk: number;
  updatedAt: string;
  location: string;
  detectedAt: string;
  eventWindow: string;
  summary: string;
  affectedVoyages: number;
  exposedUnits: string;
  customers: number;
  etaImpact: string;
  sourceCount: number;
  confidence: string;
  sources: Source[];
};

const projectsSeed: Project[] = [
  {
    id: "suez-2026",
    shortName: "수에즈 운하 운영 중단",
    title: "수에즈 운하 운영 중단 영향 분석",
    category: "Route crisis",
    status: "긴급",
    risk: 86,
    updatedAt: "방금 전",
    location: "수에즈 운하 · 이집트",
    detectedAt: "2026.08.13 09:20 KST",
    eventWindow: "8월 13일 ~ 8월 18일(추정)",
    summary:
      "대형 선박의 통행 제한 신호가 포착되어 예정 통과 항차의 노출 범위를 분석했습니다.",
    affectedVoyages: 3,
    exposedUnits: "8,420 CEU",
    customers: 4,
    etaImpact: "+3~6일",
    sourceCount: 5,
    confidence: "높음 · 92%",
    sources: [
      { name: "Suez Canal Authority", detail: "운하 운영 공지 · 09:05", tier: "1차" },
      { name: "GDELT Global News", detail: "관련 보도 4건 군집화", tier: "2차" },
      { name: "항차 운항 계획", detail: "예정 통과 오프셋 대조", tier: "1차" },
    ],
  },
  {
    id: "antwerp-strike",
    shortName: "앤트워프 항만 파업",
    title: "앤트워프 항만 파업 노출 분석",
    category: "Port disruption",
    status: "주의",
    risk: 61,
    updatedAt: "18분 전",
    location: "앤트워프 · 벨기에",
    detectedAt: "2026.08.13 08:42 KST",
    eventWindow: "8월 13일 ~ 8월 15일(예정)",
    summary: "터미널 작업 축소로 후속 기항 슬롯의 지연 가능성이 포착됐습니다.",
    affectedVoyages: 2,
    exposedUnits: "2,130 CEU",
    customers: 2,
    etaImpact: "+1~2일",
    sourceCount: 3,
    confidence: "중간 · 78%",
    sources: [
      { name: "Port of Antwerp-Bruges", detail: "터미널 운영 안내", tier: "1차" },
      { name: "GDELT Global News", detail: "관련 보도 2건", tier: "2차" },
    ],
  },
  {
    id: "eu-ets",
    shortName: "EU ETS 규제 변경",
    title: "EU ETS 적용 범위 변경 점검",
    category: "Regulatory risk",
    status: "모니터링",
    risk: 34,
    updatedAt: "1시간 전",
    location: "유럽경제지역",
    detectedAt: "2026.08.13 07:55 KST",
    eventWindow: "2027년 1월 발효 예정",
    summary: "배출권 적용 범위 변경과 관련된 항차를 선제적으로 분류했습니다.",
    affectedVoyages: 6,
    exposedUnits: "18,900 CEU",
    customers: 7,
    etaImpact: "시간 영향 없음",
    sourceCount: 4,
    confidence: "높음 · 95%",
    sources: [
      { name: "European Commission", detail: "배출권 공식 자료", tier: "1차" },
      { name: "규제 지식 그래프", detail: "항로별 적용 범위", tier: "1차" },
    ],
  },
];

const messagesSeed: Record<string, Message[]> = {
  "suez-2026": [
    {
      id: "m1",
      role: "assistant",
      paragraphs: [
        "수에즈 운하의 통행 제한 신호를 감지하고 우리 운항 그래프와 대조했습니다. 현재 사건은 경로 위기로 분류됩니다.",
      ],
      confidence: "교차 검증 완료 · 신뢰도 92%",
      sources: [
        { name: "Suez Canal Authority", detail: "운하 운영 공지", tier: "1차" },
        { name: "GDELT", detail: "관련 보도 군집", tier: "2차" },
      ],
      time: "09:24",
    },
    {
      id: "m2",
      role: "user",
      paragraphs: ["이 사건이 우리 운송에 어떤 영향을 줄까?"],
      time: "09:26",
    },
    {
      id: "m3",
      role: "assistant",
      paragraphs: [
        "기본 지속 시나리오를 적용하면 8월 13일부터 18일 사이 수에즈를 통과할 예정이던 3개 항차가 노출됩니다.",
      ],
      bullets: [
        "노출 항차: 3건 · 예상 지연 3~6일",
        "완성차 물량: 총 8,420 CEU",
        "후속 영향: 브레머하펜, 앤트워프 기항 슬롯",
        "영향 고객사: 4개사 · 안내 초안 생성 가능",
      ],
      confidence: "그래프 노출 판정 · 확정 2건 / 추정 1건",
      sources: [
        { name: "항차 운항 계획", detail: "예정 통과 오프셋 대조", tier: "1차" },
        { name: "화물 부킹 데이터", detail: "고객별 허용 범위 집계", tier: "1차" },
      ],
      time: "09:26",
    },
  ],
  "antwerp-strike": [
    {
      id: "a1",
      role: "assistant",
      paragraphs: ["앤트워프 터미널 작업 축소 공지를 포착했습니다. 후속 기항 슬롯과 연결된 2개 항차를 모니터링 중입니다."],
      confidence: "복수 출처 확인 중 · 신뢰도 78%",
      sources: [{ name: "Port of Antwerp-Bruges", detail: "운영 안내", tier: "1차" }],
      time: "08:47",
    },
  ],
  "eu-ets": [
    {
      id: "e1",
      role: "assistant",
      paragraphs: ["EU ETS 적용 범위 변경을 규제 사건으로 구조화했습니다. 발효 전 영향 항차를 사전 점검할 수 있습니다."],
      confidence: "정부 원문 확인 · 신뢰도 95%",
      sources: [{ name: "European Commission", detail: "배출권 공식 자료", tier: "1차" }],
      time: "08:03",
    },
  ],
};

const suggestedQuestions = [
  "지연 가능성이 가장 큰 항차는?",
  "고객별 영향을 정리해줘",
  "이 판단의 근거를 보여줘",
];

function buildMockAnswer(question: string, project: Project, idSeed: string): Message {
  const normalized = question.replace(/\s/g, "");
  const base = {
    id: `ai-${idSeed}`,
    role: "assistant" as const,
    time: new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false }),
    confidence: `온톨로지 판정 · ${project.confidence}`,
  };

  if (normalized.includes("고객") || normalized.includes("메일")) {
    return {
      ...base,
      paragraphs: [
        `영향 범위는 ${project.customers}개 고객사로 한정됩니다. 고객별 허용 화물과 항차만 분리해 안내 초안에 반영할 수 있습니다.`,
      ],
      bullets: [
        "수신자의 부킹 인스턴스만 포함",
        "확정과 추정 정보를 문장별로 구분",
        "자동 발송 없이 담당자 검토 후 확정",
      ],
      sources: [project.sources[0], { name: "고객 부킹 그래프", detail: "수신자 범위 검증", tier: "1차" }],
    };
  }

  if (normalized.includes("근거") || normalized.includes("출처")) {
    return {
      ...base,
      paragraphs: [
        `현재 판정은 ${project.sourceCount}개 근거와 항차 계획의 경로 일치 여부를 바탕으로 합니다. 특히 1차 출처를 우선했습니다.`,
      ],
      bullets: project.sources.map((source) => `${source.name} — ${source.detail}`),
      sources: project.sources,
    };
  }

  return {
    ...base,
    paragraphs: [
      `현재 그래프에서 ${project.affectedVoyages}개 항차와 ${project.exposedUnits}의 노출을 확인했습니다. 예상 시간 영향은 ${project.etaImpact}입니다.`,
    ],
    bullets: [
      `영향 항차 ${project.affectedVoyages}건`,
      `노출 물량 ${project.exposedUnits}`,
      `영향 고객 ${project.customers}개사`,
      `예상 시간 영향 ${project.etaImpact}`,
    ],
    sources: project.sources.slice(0, 2),
  };
}

export default function Home() {
  const [projects, setProjects] = useState<Project[]>(projectsSeed);
  const [activeId, setActiveId] = useState("suez-2026");
  const [messagesByProject, setMessagesByProject] = useState<Record<string, Message[]>>(messagesSeed);
  const [draft, setDraft] = useState("");
  const [isTyping, setIsTyping] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [mobileProjectsOpen, setMobileProjectsOpen] = useState(false);
  const [hydrated, setHydrated] = useState(false);
  const chatEndRef = useRef<HTMLDivElement>(null);

  const activeProject = projects.find((project) => project.id === activeId) ?? projects[0];
  const activeMessages = useMemo(
    () => messagesByProject[activeProject.id] ?? [],
    [activeProject.id, messagesByProject],
  );

  useEffect(() => {
    const restoreTimer = window.setTimeout(() => {
      try {
        const stored = window.localStorage.getItem("move-insight-workspace");
        if (stored) {
          const parsed = JSON.parse(stored) as {
            projects?: Project[];
            messagesByProject?: Record<string, Message[]>;
            activeId?: string;
          };
          if (parsed.projects?.length) setProjects(parsed.projects);
          if (parsed.messagesByProject) setMessagesByProject(parsed.messagesByProject);
          if (parsed.activeId) setActiveId(parsed.activeId);
        }
      } catch {
        // Keep the seeded demo workspace if browser storage is unavailable.
      }
      setHydrated(true);
    }, 0);

    return () => window.clearTimeout(restoreTimer);
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    window.localStorage.setItem(
      "move-insight-workspace",
      JSON.stringify({ projects, messagesByProject, activeId }),
    );
  }, [projects, messagesByProject, activeId, hydrated]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeMessages.length, isTyping]);

  const latestAssistantAnswers = useMemo(
    () => activeMessages.filter((message) => message.role === "assistant").slice(-3),
    [activeMessages],
  );

  function sendMessage(text = draft) {
    const value = text.trim();
    if (!value || isTyping) return;

    const messageIndex = activeMessages.length + 1;
    const idSeed = `${activeProject.id}-${messageIndex}`;
    const userMessage: Message = {
      id: `user-${idSeed}`,
      role: "user",
      paragraphs: [value],
      time: new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false }),
    };

    setMessagesByProject((current) => ({
      ...current,
      [activeProject.id]: [...(current[activeProject.id] ?? []), userMessage],
    }));
    setDraft("");
    setIsTyping(true);

    window.setTimeout(() => {
      const answer = buildMockAnswer(value, activeProject, idSeed);
      setMessagesByProject((current) => ({
        ...current,
        [activeProject.id]: [...(current[activeProject.id] ?? []), answer],
      }));
      setIsTyping(false);
    }, 850);
  }

  function createProject() {
    const title = window.prompt("새 분석 프로젝트의 이름을 입력해 주세요.");
    if (!title?.trim()) return;
    const id = `custom-${Date.now()}`;
    const project: Project = {
      id,
      shortName: title.trim(),
      title: title.trim(),
      category: "New analysis",
      status: "모니터링",
      risk: 10,
      updatedAt: "방금 전",
      location: "분석 대상 미지정",
      detectedAt: new Date().toLocaleString("ko-KR"),
      eventWindow: "분석 중",
      summary: "새 사건 분석을 위한 프로젝트입니다. 질문을 입력해 분석을 시작하세요.",
      affectedVoyages: 0,
      exposedUnits: "분석 중",
      customers: 0,
      etaImpact: "분석 중",
      sourceCount: 0,
      confidence: "대기",
      sources: [],
    };
    setProjects((current) => [project, ...current]);
    setMessagesByProject((current) => ({
      ...current,
      [id]: [
        {
          id: `welcome-${id}`,
          role: "assistant",
          paragraphs: ["새 분석 프로젝트가 준비됐습니다. 사건이나 궁금한 영향을 입력해 주세요."],
          time: "지금",
        },
      ],
    }));
    setActiveId(id);
    setMobileProjectsOpen(false);
  }

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <button
            className="mobile-projects-button"
            onClick={() => setMobileProjectsOpen((open) => !open)}
            aria-label="프로젝트 목록 열기"
          >
            ☰
          </button>
          <div className="brand-mark" aria-hidden="true">
            <span />
            <span />
            <span />
          </div>
          <div>
            <div className="brand-name">MOVE INSIGHT</div>
            <div className="brand-caption">Global Logistics Risk Copilot</div>
          </div>
        </div>

        <div className="topbar-actions">
          <div className="connection-state"><i /> 온톨로지 연결 준비</div>
          <button className="report-primary" onClick={() => setReportOpen(true)}>
            <span>▤</span> 보고서 생성
          </button>
          <div className="profile" aria-label="사용자 프로필">JW</div>
        </div>
      </header>

      <div className="workspace">
        <aside className={`project-sidebar ${mobileProjectsOpen ? "is-open" : ""}`}>
          <div className="sidebar-heading">
            <div>
              <span className="eyebrow">위기 워크스페이스</span>
              <h2>분석 프로젝트</h2>
            </div>
            <button className="new-project" onClick={createProject} aria-label="새 프로젝트">
              +
            </button>
          </div>

          <div className="project-list">
            {projects.map((project) => (
              <button
                key={project.id}
                className={`project-card ${project.id === activeProject.id ? "active" : ""}`}
                onClick={() => {
                  setActiveId(project.id);
                  setMobileProjectsOpen(false);
                }}
              >
                <span className={`status-dot status-${project.status}`} />
                <span className="project-card-copy">
                  <strong>{project.shortName}</strong>
                  <small>{project.category}</small>
                </span>
                <span className="project-card-meta">
                  <b>{project.risk}</b>
                  <small>{project.updatedAt}</small>
                </span>
              </button>
            ))}
          </div>

          <div className="sidebar-footer">
            <span>시연 워크스페이스</span>
            <small>대화는 이 브라우저에 자동 저장됩니다.</small>
          </div>
        </aside>

        <section className="chat-panel">
          <div className="chat-heading">
            <div>
              <div className="title-line">
                <h1>{activeProject.title}</h1>
                <span className={`risk-pill risk-${activeProject.status}`}>{activeProject.status}</span>
              </div>
              <p>{activeProject.location} <span>·</span> 최종 갱신 {activeProject.updatedAt}</p>
            </div>
            <button className="heading-more" aria-label="프로젝트 더보기">···</button>
          </div>

          <div className="chat-scroll">
            <article className="event-context">
              <div className="context-icon" aria-hidden="true">⚠</div>
              <div className="context-main">
                <div className="context-kicker">AI EVENT BRIEF · 시연 데이터</div>
                <h3>{activeProject.shortName}</h3>
                <p>{activeProject.summary}</p>
                <div className="event-facts">
                  <span><small>감지 시각</small>{activeProject.detectedAt}</span>
                  <span><small>영향 기간</small>{activeProject.eventWindow}</span>
                  <span><small>근거</small>{activeProject.sourceCount}개 출처</span>
                </div>
              </div>
              <div className="context-confidence">
                <small>판정 신뢰도</small>
                <strong>{activeProject.confidence}</strong>
              </div>
            </article>

            <div className="conversation-label"><span /> 분석 대화 시작 <span /></div>

            <div className="messages" aria-live="polite">
              {activeMessages.map((message) => (
                <article key={message.id} className={`message-row ${message.role}`}>
                  {message.role === "assistant" && <div className="assistant-avatar">M</div>}
                  <div className="message-wrap">
                    <div className="message-meta">
                      <strong>{message.role === "assistant" ? "MOVE Insight" : "나"}</strong>
                      <span>{message.time}</span>
                    </div>
                    <div className="message-bubble">
                      {message.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
                      {message.bullets && (
                        <ul>
                          {message.bullets.map((bullet) => <li key={bullet}>{bullet}</li>)}
                        </ul>
                      )}
                      {message.confidence && <div className="confidence-note">✓ {message.confidence}</div>}
                      {message.sources && message.sources.length > 0 && (
                        <div className="message-sources">
                          {message.sources.map((source, index) => (
                            <div className="source-chip" key={`${source.name}-${index}`}>
                              <span>{source.tier}</span>
                              <div><strong>{source.name}</strong><small>{source.detail}</small></div>
                            </div>
                          ))}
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
              {suggestedQuestions.map((question) => (
                <button key={question} onClick={() => sendMessage(question)}>{question}</button>
              ))}
            </div>
            <div className="composer">
              <textarea
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    sendMessage();
                  }
                }}
                placeholder="이 사건의 영향을 물어보세요…"
                rows={1}
                aria-label="질문 입력"
              />
              <div className="composer-actions">
                <span>근거 기반 답변 · Shift + Enter로 줄바꿈</span>
                <button onClick={() => sendMessage()} disabled={!draft.trim() || isTyping} aria-label="질문 전송">↑</button>
              </div>
            </div>
          </div>
        </section>

        <aside className="insight-panel">
          <div className="insight-heading">
            <span className="eyebrow">LIVE EXPOSURE</span>
            <h2>영향 스냅샷</h2>
          </div>

          <section className="risk-score-card">
            <div className="risk-ring" style={{ "--risk": `${activeProject.risk * 3.6}deg` } as React.CSSProperties}>
              <div><strong>{activeProject.risk}</strong><span>/100</span></div>
            </div>
            <div>
              <span className="risk-label">종합 위기 지수</span>
              <h3>{activeProject.status === "긴급" ? "즉시 검토 필요" : "지속 모니터링"}</h3>
              <p>보도 신호와 실제 그래프 노출도를 결합한 결과입니다.</p>
            </div>
          </section>

          <section className="metric-grid">
            <div><span>영향 항차</span><strong>{activeProject.affectedVoyages}<small>건</small></strong><em>그래프 일치</em></div>
            <div><span>노출 물량</span><strong>{activeProject.exposedUnits}</strong><em>확정+추정</em></div>
            <div><span>고객사</span><strong>{activeProject.customers}<small>개사</small></strong><em>수신자 범위</em></div>
            <div><span>ETA 영향</span><strong>{activeProject.etaImpact}</strong><em>기본 시나리오</em></div>
          </section>

          <section className="insight-section">
            <div className="section-title"><h3>영향 경로</h3><span>{activeProject.affectedVoyages}개 항차</span></div>
            <div className="route-flow">
              <div><i /> <span><small>사건</small>{activeProject.shortName}</span></div>
              <div><i /> <span><small>경로</small>{activeProject.location}</span></div>
              <div><i /> <span><small>운영 영향</small>{activeProject.exposedUnits} · {activeProject.customers}개사</span></div>
            </div>
          </section>

          <section className="insight-section source-list-section">
            <div className="section-title"><h3>확인된 근거</h3><span>{activeProject.sourceCount}</span></div>
            {activeProject.sources.slice(0, 3).map((source, index) => (
              <div className="source-list-item" key={`${source.name}-${index}`}>
                <span>{source.tier}</span>
                <div><strong>{source.name}</strong><small>{source.detail}</small></div>
                <b>✓</b>
              </div>
            ))}
          </section>

          <button className="report-secondary" onClick={() => setReportOpen(true)}>
            <span>▤</span>
            <div><strong>이 분석으로 보고서 생성</strong><small>고정 양식으로 미리보기 및 PDF 저장</small></div>
            <b>→</b>
          </button>
        </aside>
      </div>

      {reportOpen && (
        <div className="report-overlay" role="dialog" aria-modal="true" aria-label="보고서 미리보기">
          <div className="report-toolbar">
            <div>
              <strong>물류 리스크 영향 분석 보고서</strong>
              <span>미리보기 · {activeProject.title}</span>
            </div>
            <div>
              <button onClick={() => setReportOpen(false)}>닫기</button>
              <button className="print-button" onClick={() => window.print()}>↓ PDF 저장</button>
            </div>
          </div>

          <article className="report-page">
            <header className="report-cover">
              <div className="report-brand">
                <div className="brand-mark report-mark" aria-hidden="true"><span /><span /><span /></div>
                <strong>MOVE INSIGHT</strong>
              </div>
              <div className="report-classification">대내 검토용 · AI 초안</div>
              <p>GLOBAL LOGISTICS RISK INTELLIGENCE</p>
              <h1>{activeProject.title}</h1>
              <div className="report-lead">{activeProject.summary}</div>
              <div className="report-meta-row">
                <div><span>보고서 ID</span><strong>MI-{activeProject.id.toUpperCase()}</strong></div>
                <div><span>생성 일시</span><strong>2026.08.13 · 13:40 KST</strong></div>
                <div><span>신뢰 수준</span><strong>{activeProject.confidence}</strong></div>
              </div>
            </header>

            <section className="report-kpis">
              <div><span>위기 지수</span><strong>{activeProject.risk}<small>/100</small></strong></div>
              <div><span>영향 항차</span><strong>{activeProject.affectedVoyages}<small>건</small></strong></div>
              <div><span>노출 물량</span><strong>{activeProject.exposedUnits}</strong></div>
              <div><span>예상 ETA 영향</span><strong>{activeProject.etaImpact}</strong></div>
            </section>

            <section className="report-section">
              <div className="report-section-number">01</div>
              <div className="report-section-body">
                <h2>사건 개요</h2>
                <table>
                  <tbody>
                    <tr><th>사건 유형</th><td>{activeProject.category}</td><th>위치</th><td>{activeProject.location}</td></tr>
                    <tr><th>최초 감지</th><td>{activeProject.detectedAt}</td><th>영향 기간</th><td>{activeProject.eventWindow}</td></tr>
                  </tbody>
                </table>
              </div>
            </section>

            <section className="report-section">
              <div className="report-section-number">02</div>
              <div className="report-section-body">
                <h2>운영 영향 판정</h2>
                <p>
                  온톨로지 경로 대조 결과, 본 사건과 관련된 항차는 {activeProject.affectedVoyages}건이며
                  총 {activeProject.exposedUnits}의 화물과 {activeProject.customers}개 고객사가 영향 범위에 포함됩니다.
                  기본 지속 시나리오에서의 예상 ETA 영향은 {activeProject.etaImpact}입니다.
                </p>
                <div className="report-callout">
                  <span>중요</span>
                  <p>본 판정은 권고가 아닌 현재 그래프상 노출 조회 결과입니다. 운항 의사결정 전 담당자 검토가 필요합니다.</p>
                </div>
              </div>
            </section>

            <section className="report-section">
              <div className="report-section-number">03</div>
              <div className="report-section-body">
                <h2>대화 기반 핵심 분석</h2>
                <div className="report-findings">
                  {latestAssistantAnswers.map((message, index) => (
                    <div key={message.id}>
                      <span>{String(index + 1).padStart(2, "0")}</span>
                      <div>
                        <p>{message.paragraphs.join(" ")}</p>
                        {message.bullets && <ul>{message.bullets.slice(0, 3).map((bullet) => <li key={bullet}>{bullet}</li>)}</ul>}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </section>

            <section className="report-section">
              <div className="report-section-number">04</div>
              <div className="report-section-body">
                <h2>근거 및 검증 이력</h2>
                <div className="report-source-list">
                  {activeProject.sources.map((source, index) => (
                    <div key={`${source.name}-${index}`}>
                      <span>{source.tier}</span>
                      <strong>{source.name}</strong>
                      <p>{source.detail}</p>
                      <b>VERIFIED</b>
                    </div>
                  ))}
                </div>
              </div>
            </section>

            <footer className="report-footer">
              <div><strong>MOVE INSIGHT</strong><span>Evidence-backed logistics intelligence</span></div>
              <p>본 문서는 시연용 데이터로 생성된 AI 초안입니다. 외부 전달 전 출처와 수치를 다시 확인하세요.</p>
              <span>1 / 1</span>
            </footer>
          </article>
        </div>
      )}
    </main>
  );
}
