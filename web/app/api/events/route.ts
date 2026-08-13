/**
 * 지금 그래프에 있는 사건 목록
 *
 * 좌측 워크스페이스 목록의 원천이다. 화면에 사건을 하드코딩하지 않는 이유:
 * 목록에 있는데 그래프에 없는 사건이 생기면, 사용자가 그걸 눌러 질문했을 때
 * '매칭 실패'가 나온다. 그러면 커버리지 로그에 실제로는 존재하지 않는
 * 미매칭이 쌓여 온톨로지 확장 대상 목록이 오염된다.
 */

import { NextResponse } from "next/server";

import { events } from "@/lib/chatbot";

export const dynamic = "force-dynamic";

export async function GET() {
  try {
    return NextResponse.json(await events());
  } catch (e) {
    const detail = e instanceof Error ? e.message : String(e);
    console.error("chatbot /events 실패:", detail);
    return NextResponse.json(
      { error: "진단 서비스에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요." },
      { status: 502 },
    );
  }
}
