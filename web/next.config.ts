import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 컨테이너에 넣을 최소 산출물만 만든다. 이게 없으면 `.next/standalone` 이
  // 생기지 않아 Dockerfile 의 COPY 가 실패하고, node_modules 전체를 이미지에
  // 넣게 되어 콜드 스타트가 길어진다 — Cloud Run 에서는 이미지 크기가 곧
  // 첫 응답 지연이다.
  output: "standalone",
};

export default nextConfig;
