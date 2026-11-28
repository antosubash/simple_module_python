# syntax=docker/dockerfile:1.7
# App image for a workspace-layout SimpleModule host.
#
# One builder stage holds both uv and Node: the Vite build imports
# modules.generated.{ts,css}, which `smpy gen-pages` emits from the
# *installed Python modules* — so the frontend cannot build in a
# Node-only stage. The same image also serves the celery worker/beat
# services (background_tasks): docker-compose swaps the command.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm AS builder

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Node 24 for the Vite build.
RUN curl -fsSL https://deb.nodesource.com/setup_24.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Warm the third-party dep layer before copying the full source; workspace
# members themselves install after the real COPY below.
COPY pyproject.toml uv.lock* ./
COPY host/pyproject.toml host/
COPY modules/ modules/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --all-packages --no-dev --no-install-workspace

COPY package.json package-lock.json* ./
COPY host/client_app/package.json host/client_app/
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --all-packages --no-dev

# Page manifest + generated module imports, the app's i18n keys (module pages
# read `keys.<module>`, which the published @simple-module-py/i18n lacks), then
# the production bundle.
RUN cd host && uv run --no-sync python -m simple_module_hosting sync-js-deps --host-client-app=client_app
RUN cd host && uv run python -m simple_module_hosting gen-pages --host-dir=client_app
RUN cd host && uv run python -m simple_module_hosting gen-i18n
RUN npm run build

# Re-sync so hatch force-include picks up freshly built module static/dist.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --all-packages --no-dev

# node_modules never ships in the runtime image.
RUN rm -rf node_modules host/client_app/node_modules

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SM_PROJECT_ROOT=/app \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app /app

# Keep default ./uploads on the shared data volume for both app and workers.
RUN mkdir -p /app/data/uploads \
    && ln -s /app/data/uploads /app/uploads \
    && ln -s /app/data/uploads /app/host/uploads \
    && useradd --system --uid 10001 --home /app --shell /usr/sbin/nologin app \
    && chown -R app:app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

# `upgrade heads` (plural) applies every per-module migration branch;
# `upgrade head` (singular) errors once a second module ships its own
# branch label.
WORKDIR /app/host
CMD ["sh", "-c", "alembic upgrade heads && uvicorn main:app --host 0.0.0.0 --port 8000"]
