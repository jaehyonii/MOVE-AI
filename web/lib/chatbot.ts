/**
 * chatbot 서비스 호출 클라이언트 — **서버 전용**
 *
 * 이 파일은 클라이언트 컴포넌트에서 임포트하면 안 된다. chatbot 은 비공개
 * Cloud Run 서비스이고, 호출에는 ID 토큰이 필요하다. 토큰을 브라우저로
 * 내보내는 순간 비공개로 둔 의미가 없어진다.
 *
 * ## 왜 ID 토큰인가
 *
 * Cloud Run 서비스끼리는 localhost 가 아니라 각자의 HTTPS 엔드포인트로
 * 통신한다. chatbot 을 공개로 두면 누구나 /ask 를 호출할 수 있고, 그건 곧
 * 남이 우리 Vertex 호출 비용을 쓴다는 뜻이다. 그래서 chatbot 은
 * `--no-allow-unauthenticated` 로 막고, web 의 서비스 계정에 run.invoker 를
 * 준 뒤 여기서 ID 토큰을 붙인다.
 *
 * 토큰은 메타데이터 서버에서 받는다. Cloud Run 안에서만 닿는 주소라
 * 로컬 개발에서는 실패하는데, 그때는 인증 없이 로컬 chatbot 을 부른다
 * (CHATBOT_URL 이 localhost 이면 애초에 토큰을 요청하지 않는다).
 */

/**
 * 설정은 **호출 시점에** 읽는다. 모듈 최상단에서 `const X = process.env.X` 로
 * 잡으면 번들 시점 값이 상수로 굳어, 런타임에 주입한 값이 무시된다.
 *
 * 이건 이론이 아니라 실제로 겪은 버그다. Cloud Run 의 `--set-env-vars` 는
 * 런타임 주입이므로 빌드 때는 존재하지 않는다. 최상단에서 읽으면 폴백인
 * `http://127.0.0.1:8000` 이 박히고, 컨테이너 안에는 그 포트에 아무것도
 * 없어서 모든 요청이 `fetch failed` 로 죽는다 — 그런데 그 메시지는 설정
 * 문제라는 걸 전혀 알려주지 않는다.
 */
function chatbotUrl(): string {
  return process.env.CHATBOT_URL?.trim() || "http://127.0.0.1:8000";
}

// 라우팅에 LLM 호출이 들어가므로 몇 초가 걸린다. 무한정 매달리지 않도록
// 상한을 둔다 — 상한이 없으면 chatbot 이 죽었을 때 web 의 요청이 쌓인다.
function timeoutMs(): number {
  return Number(process.env.CHATBOT_TIMEOUT_MS ?? 60_000);
}

const METADATA_TOKEN_URL =
  "http://metadata.google.internal/computeMetadata/v1/instance/" +
  "service-accounts/default/identity";

/** 토큰은 1시간 유효하다. 요청마다 받으면 지연이 붙는다. */
let cachedToken: { value: string; expiresAt: number } | null = null;

function isLocal(url: string): boolean {
  return url.includes("127.0.0.1") || url.includes("localhost");
}

async function identityToken(audience: string): Promise<string | null> {
  if (isLocal(audience)) return null;

  // 로컬 개발에서 배포된 chatbot 을 부르는 경로. 메타데이터 서버는 Cloud Run
  // 안에서만 닿으므로, 밖에서는 토큰을 직접 넣어준다:
  //   $env:CHATBOT_ID_TOKEN = gcloud auth print-identity-token
  // 배포 환경에는 설정하지 않는다 — 설정하면 만료된 토큰이 메타데이터 서버를
  // 이기고, 증상은 "가끔 401"이라는 재현 어려운 형태로 나온다.
  const injected = process.env.CHATBOT_ID_TOKEN?.trim();
  if (injected) return injected;

  const now = Date.now();
  if (cachedToken && cachedToken.expiresAt > now + 60_000) {
    return cachedToken.value;
  }

  const res = await fetch(
    `${METADATA_TOKEN_URL}?audience=${encodeURIComponent(audience)}`,
    { headers: { "Metadata-Flavor": "Google" }, cache: "no-store" },
  );
  if (!res.ok) {
    // 조용히 인증 없이 보내지 않는다. 그러면 chatbot 이 403 을 주고,
    // 증상은 "인증 설정이 잘못됐다"가 아니라 "챗봇이 대답을 안 한다"로 보인다.
    throw new Error(
      `ID 토큰을 받지 못했다 (${res.status}). Cloud Run 밖에서 실행 중이거나 ` +
        `서비스 계정에 권한이 없다.`,
    );
  }

  const value = (await res.text()).trim();
  // 실제 만료는 토큰 안에 있지만, 55분으로 잡아도 충분하다.
  cachedToken = { value, expiresAt: now + 55 * 60_000 };
  return value;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const base = chatbotUrl();
  const token = await identityToken(base);
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((init.headers as Record<string, string>) ?? {}),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let res: Response;
  try {
    res = await fetch(`${base}${path}`, {
      ...init,
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
      cache: "no-store",
    });
  } catch (e) {
    // Node 의 `fetch failed` 는 무엇에 실패했는지 말해주지 않는다. 어디로
    // 걸었는지를 함께 올린다 — 설정이 안 잡혀 기본값(localhost)으로 나간
    // 경우가 가장 흔한데, 원문 메시지만으로는 그걸 알 수 없다.
    const reason = e instanceof Error ? (e.cause ?? e.message) : String(e);
    throw new Error(`chatbot ${base}${path} 에 닿지 못했다: ${reason}`);
  }

  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(
      `chatbot ${base}${path} 실패: HTTP ${res.status} ${body.slice(0, 300)}`);
  }
  return (await res.json()) as T;
}

/**
 * 라우팅 결정. 답을 검토하려면 이게 있어야 한다.
 *
 * `confidence` 와 `scope` 는 다른 축이다 — confidence 는 '템플릿을 맞게
 * 골랐나', scope 는 '애초에 고를 게 있나'다. UI 에서 둘을 뭉치면
 * '자신 있게 고른 엉뚱한 답'을 사용자에게 걸러줄 수 없다.
 */
export type Decision = {
  template: string;
  template_title: string;
  scope: "answerable" | "advisory" | "unsupported" | "irrelevant";
  confidence: "high" | "medium" | "low";
  source: "llm" | "keyword";
  entity_alias: string;
  entity_kind: string;
  evidence_span: string;
  /** 비어 있지 않으면 이 답의 라우팅은 LLM 이 아니라 키워드 규칙이 골랐다. */
  fallback_reason: string;
};

export type Failure = {
  /** routing | advisory | unsupported | irrelevant | entity_missing | unmatched | rejected */
  kind: string;
  detail: string;
};

export type Evidence = {
  headline: string;
  sourceName: string;
  sourceTier: string;
  publishedAt: string;
  articleUrl: string | null;
  evidenceQuote: string | null;
};

export type AskResponse = {
  question: string;
  /** 실패 없이 조회까지 갔는가. **0건도 true 다.** */
  ok: boolean;
  decision: Decision | null;
  entity_uri: string | null;
  matched_on: string | null;
  columns: string[];
  rows: Record<string, string | null>[];
  evidence: Evidence[];
  row_count: number;
  /** 템플릿이 선언한 계산의 전제. 0건일 때도 온다 — 반드시 함께 보여준다. */
  note: string;
  failure: Failure | null;
  markdown: string;
  elapsed_ms: number;
};

export type TemplateInfo = {
  key: string;
  title: string;
  when: string;
  params: Record<string, string>;
  output_columns: string[];
  note: string;
};

export type Health = {
  status: string;
  triples: number;
  templates: number;
  as_of: string;
  llm_available: boolean;
  routing_backend: string;
  default_model: string;
  known_models: string[];
  log_sink: string;
  data_mode: "demo" | "production";
  graph_source: string;
  graph_version: string;
  graph_refresh_error: string;
  event_data: "synthetic" | "verified-news";
  operation_data: "synthetic";
  synthetic_data: boolean;
};

export function ask(question: string, useLlm = true): Promise<AskResponse> {
  return call<AskResponse>("/ask", {
    method: "POST",
    body: JSON.stringify({ question, use_llm: useLlm }),
  });
}

export function health(): Promise<Health> {
  return call<Health>("/health");
}

export function templates(): Promise<TemplateInfo[]> {
  return call<TemplateInfo[]>("/templates");
}

export function events(): Promise<Record<string, string | null>[]> {
  return call<Record<string, string | null>[]>("/events");
}
