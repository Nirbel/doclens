# Build from the repository root:  docker build -f web/Dockerfile .
FROM node:22-slim

RUN corepack enable
WORKDIR /app

COPY web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY web/ ./

# NEXT_PUBLIC_* values are baked into the browser bundle at build time, so the address the
# browser will use to reach the API has to be known here.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN pnpm build

EXPOSE 3000
CMD ["pnpm", "start", "--port", "3000"]
