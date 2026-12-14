#!/usr/bin/env bash
# Start the API (and the web app once web/ exists) together. Ctrl-C stops both.
# Ports are 8000 and 3000; if something else already uses one, set API_PORT or WEB_PORT.
set -euo pipefail
cd "$(dirname "$0")"

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"

pids=()
cleanup() {
  for pid in "${pids[@]:-}"; do kill "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT INT TERM

# The API only lets this web origin call it (CORS); the web app is told where the API is.
(cd api && WEB_ORIGIN="http://localhost:$WEB_PORT" uv run uvicorn app.main:app --reload --port "$API_PORT") &
pids+=($!)

if [ -f web/package.json ]; then
  (cd web && NEXT_PUBLIC_API_URL="http://localhost:$API_PORT" pnpm dev --port "$WEB_PORT") &
  pids+=($!)
fi

wait
