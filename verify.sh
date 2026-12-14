#!/usr/bin/env bash
# One gate for the whole project. Any failing step stops the script with a non-zero exit code.
# The web checks run only once web/ exists (milestone M4).
set -euo pipefail
cd "$(dirname "$0")"

echo "== api: ruff =="
(cd api && uv run ruff check . && uv run ruff format --check .)

echo "== api: mypy =="
(cd api && uv run mypy app scripts)

echo "== api: pytest =="
(cd api && uv run pytest)

if [ -f web/package.json ]; then
  echo "== web: tsc, eslint, vitest =="
  (cd web && pnpm exec tsc --noEmit && pnpm exec eslint . && pnpm exec vitest run)
  echo "== web: playwright =="
  (cd web && pnpm exec playwright test)
fi

echo "verify: all checks passed"
