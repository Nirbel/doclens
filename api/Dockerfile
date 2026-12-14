# Build from the repository root:  docker build -f api/Dockerfile .
# The app finds its data folder two levels above app/, so everything lives under /app.
FROM python:3.12-slim

RUN pip install --no-cache-dir uv
WORKDIR /app/api

# Dependencies first, so editing code does not reinstall them.
COPY api/pyproject.toml api/uv.lock ./
RUN uv sync --frozen --no-dev

COPY api/app ./app
COPY api/scripts ./scripts
# The example manual, which guest mode indexes at startup.
COPY web/public/samples /app/web/public/samples

ENV PATH="/app/api/.venv/bin:$PATH"
EXPOSE 8000
# One worker on purpose: the rate limiter, replay cache and embedded Qdrant are per process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
