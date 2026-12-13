# GitAffinity: one container serving the FastAPI search API and the compiled React app.

FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG VITE_SITE_ORIGIN
RUN npm run build

FROM python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
# The versioned search benchmark query set, so the benchmark job can run from this image.
COPY eval_data/search-benchmark-v1.json eval_data/relevance-v1.json eval_data/relevance-rubric-v1.md eval_data/
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist /app/frontend/dist
# tiktoken downloads its encoding on first use; bake it into the image.
ENV TIKTOKEN_CACHE_DIR=/app/.tiktoken
RUN /app/.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
RUN useradd --system --uid 10001 app && chown -R app /app
USER app
ENV GA_STATIC_DIR=/app/frontend/dist PORT=8080
EXPOSE 8080
CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn git_affinity.api.app:app --host 0.0.0.0 --port ${PORT} --no-access-log --proxy-headers --forwarded-allow-ips='*'"]
