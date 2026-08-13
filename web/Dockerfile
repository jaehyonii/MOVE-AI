# Next.js 프런트엔드 — Cloud Run
#
# 빌드 컨텍스트는 이 디렉터리(web/)다.
#
# ## 전제 두 가지 — 코드를 붙여넣은 뒤 확인할 것
#
# 1) `next.config.js` 에 `output: 'standalone'` 이 있어야 한다.
#    없으면 마지막 단계의 `.next/standalone` 이 생기지 않아 COPY 가 실패한다.
#    이 옵션이 없으면 node_modules 전체를 이미지에 넣어야 해서 수백 MB가 되고,
#    Cloud Run 은 이미지 크기가 곧 콜드 스타트 시간이라 그 차이가 응답에 보인다.
#
# 2) 패키지 매니저는 npm 을 가정했다. pnpm/yarn 이면 아래 install 단계를 바꾼다.
#    락파일을 지우고 `npm install` 로 때우지 않는다 — 락파일이 없으면 빌드마다
#    다른 의존성 트리가 나오고, "로컬에선 되는데 배포에서만" 이 재현되지 않는다.

# ---- 1단계: 의존성 -----------------------------------------------------
FROM node:22-slim AS deps
WORKDIR /app
# 락파일까지 복사해 재현 가능한 설치를 한다.
COPY package.json package-lock.json* ./
RUN npm ci

# ---- 2단계: 빌드 -------------------------------------------------------
FROM node:22-slim AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# 빌드 시점에 확정되는 공개 설정이 있으면 여기서 받는다.
# 주의: NEXT_PUBLIC_* 는 번들에 박혀 브라우저로 나간다. chatbot 의 내부 URL 을
# 여기 넣지 않는다 — 서버에서만 쓰는 값은 런타임 환경변수로 준다.
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

# ---- 3단계: 실행 -------------------------------------------------------
FROM node:22-slim AS runner
WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1

# 비루트로 돌린다.
RUN groupadd --gid 10001 nodejs \
    && useradd --uid 10001 --gid nodejs --create-home nextjs

# standalone 산출물은 필요한 node_modules 만 품고 있다.
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=builder --chown=nextjs:nodejs /app/public ./public

USER nextjs

# Cloud Run 이 PORT 를 주입한다(기본 8080). 하드코딩하면 배포에서만 실패한다.
ENV PORT=8080 HOSTNAME=0.0.0.0
EXPOSE 8080

# standalone 빌드의 진입점. exec 로 PID 1 을 넘겨 SIGTERM 이 도달하게 한다.
CMD ["node", "server.js"]
