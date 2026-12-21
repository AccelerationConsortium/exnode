# =============================================================================
# ExNodeFactory API - FastAPI Server
# =============================================================================
# Runs the FastAPI REST API the UI talks to, and auto-mounts every discovered
# ExNode Type. Headless Linux; network devices (a serial device needs its
# device node passed through, see docker-compose.yaml).
#
# Built with uv so the image resolves dependencies exactly like the host
# `uv run uvicorn ...` workflow, from the committed uv.lock.
# =============================================================================

FROM python:3.11-slim

LABEL org.opencontainers.image.title="ExNodeFactory API"
LABEL org.opencontainers.image.description="FastAPI REST API for ExNodeFactory Execution Nodes"

# Pinned uv binary (matches the host toolchain that produced uv.lock).
COPY --from=ghcr.io/astral-sh/uv:0.11.9 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Build backend (hatchling) reads README.md + src/execution_node; uv.lock pins
# the exact resolution, so --frozen installs reproducibly without re-resolving.
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/

# Runtime extras to install (space-separated), from the locked resolution:
#   api        - fastapi + uvicorn
#   db         - sqlalchemy + pure-Python pg8000 (no gcc/libpq needed)
#   incubator  - pylabrobot[sila]  (PLR_inheco SciLA driver)
#
# The default (api + db) suits a node whose drivers need nothing extra, such as
# the mock centrifuge. An incubator node overrides it:
#   --build-arg EXNODE_EXTRAS="api db incubator"
# ExNode drivers load lazily, so an api+db image still mounts every ExNode's REST
# routes; the heavy extras are only needed to actually connect that hardware.
ARG EXNODE_EXTRAS="api db"

RUN uv sync --frozen $(for e in $EXNODE_EXTRAS; do printf ' --extra %s' "$e"; done)

# Non-root runtime user (owns /app incl. the venv built above).
RUN useradd --create-home --shell /bin/bash exnode && chown -R exnode:exnode /app
USER exnode

# Put the project venv first so `uvicorn`/`python` resolve to it.
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

# Host/port come from env so the same image works bridged (default :8000, mapped
# by compose) or with network_mode: host (bind the host's :8881 directly). Shell
# form is required for ${VAR} expansion.
ENV EXNODE_API_HOST=0.0.0.0 \
    EXNODE_API_PORT=8000

# Liveness against the real /health endpoint (urlopen raises -> non-zero exit on failure).
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://localhost:%s/health' % os.environ.get('EXNODE_API_PORT','8000'))" || exit 1

CMD uvicorn execution_node.api:app --host "${EXNODE_API_HOST}" --port "${EXNODE_API_PORT}"
