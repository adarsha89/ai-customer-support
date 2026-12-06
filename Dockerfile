# syntax=docker/dockerfile:1
# Step 12a: one image for api, ui, mcp and (step 14) worker. Built once, promoted unchanged;
# configuration only through environment variables; non-root; no secrets in any layer.
# Pattern: https://docs.astral.sh/uv/guides/integration/docker/ (intermediate layers).

ARG PYTHON_VERSION=3.13

# --- build: resolve and install dependencies with uv ------------------------------------
FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_NO_DEV=1
WORKDIR /app

# Dependencies only (cached until uv.lock / pyproject.toml change). --locked: fail if the
# lockfile is stale instead of resolving something new inside the build.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project

# Then the project itself (changes often: a cheap layer).
COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked

# --- runtime: no uv, no build cache, non-root --------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS runtime
RUN groupadd --system app && useradd --system --gid app --home-dir /app --no-create-home app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
# .chroma (index) and .data (conversation memory, SQL repository) are volumes in compose.
# Step 15: on ECS the root filesystem is read-only; /app/.data is the one writable volume
# (Chroma goes to /app/.data/chroma there). TMPDIR points into it, because /tmp is read-only too.
RUN mkdir -p /app/.chroma /app/.data/tmp && chown -R app:app /app/.chroma /app/.data
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    APP_MCP_HOST=127.0.0.1 \
    TMPDIR=/app/.data/tmp
USER app
# After USER and chown: ECS (and Docker) seed an empty volume at this path with the image's
# content and ownership, so the non-root user can write to it.
VOLUME ["/app/.data"]

EXPOSE 8000 8501
# Default: the API. compose overrides the command for ui / ingest.
CMD ["fastapi", "run", "app/main.py", "--host", "0.0.0.0", "--port", "8000"]
