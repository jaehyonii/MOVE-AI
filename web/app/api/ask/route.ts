/**
 * 브라우저 -> web -> chatbot 프록시
 *
 * 브라우저가 chatbot 을 직접 부르지 않는 이유: 그러려면 chatbot 이 공개여야
 * 하고, 그러면 /ask 가 인터넷에 열려 Vertex 호출 비용이 무방비가 된다.
 * 여기서 서버 사이드로 한 번 받아 ID 토큰을 붙여 넘긴다.
 *
 * ## 실패를 200 으로 되돌려준다
 *
 * chatbot 의 /ask 와 같은 규칙이다. 라우팅 실패·범위 밖 판정은 이 시스템의
 * 정상 동작이고 각각 `failure.kind` 로 이름이 붙는데, HTTP 오류로 바꾸면
 * '서버가 고장났다'와 '답할 수 없는 질문이다'가 한 덩어리가 된다.
 * 여기서 500 을 내는 건 chatbot 에 닿지 못했을 때뿐이다.
 */

import { NextResponse } from "next/server";

import { ask } from "@/lib/chatbot";

// 매 요청 chatbot 에 물어야 한다. 캐시되면 그래프가 바뀌어도 옛 답이 나간다.
export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  let question: unknown;
  let useLlm = true;

  try {
    const body = await request.json();
    question = body?.question;
    if (typeof body?.use_llm === "boolean") useLlm = body.use_llm;
  } catch {
    return NextResponse.json({ error: "JSON 본문을 읽지 못했다" }, { status: 400 });
  }

  if (typeof question !== "string" || question.trim() === "") {
    return NextResponse.json({ error: "question 이 필요하다" }, { status: 400 });
  }

  try {
    return NextResponse.json(await ask(question.trim(), useLlm));
  } catch (e) {
    // 여기 오는 건 chatbot 에 닿지 못한 경우다. 빈 결과로 바꾸지 않는다 —
    // 사용자가 그걸 '영향 없음'으로 읽는다.
    const detail = e instanceof Error ? e.message : String(e);
    console.error("chatbot 호출 실패:", detail);
    return NextResponse.json(
      { error: "진단 서비스에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요." },
      { status: 502 },
    );
  }
}
