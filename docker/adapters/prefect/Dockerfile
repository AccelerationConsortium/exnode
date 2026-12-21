FROM python:3.11-slim

WORKDIR /app

# System dependencies
RUN apt-get update && apt-get install -y gcc && rm -rf /var/lib/apt/lists/*

# Dependencies. The two requirements files say WHAT to install; uv.lock says
# WHICH VERSION. Without the lock as constraints, pip took the newest release of
# everything the files leave open (fastapi>=0.110 resolved to a version the
# project never tested, and Prefect's own server code fails to import on it).
# uv is used only to export the lock; it is the binary docker/api/Dockerfile pins.
COPY --from=ghcr.io/astral-sh/uv:0.11.9 /uv /bin/uv
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-hashes --no-emit-project --extra prefect --extra api --extra db \
        --format requirements-txt -o /tmp/constraints.txt
COPY docker/adapters/prefect/requirements.txt .
COPY requirements.txt ./requirements-core.txt
RUN pip install --no-cache-dir -r requirements.txt -r requirements-core.txt -c /tmp/constraints.txt

# Copy ExNodeFactory source (adapter + tasks)
COPY src/ src/

# Copy flow files
COPY flows/ flows/

ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1

# Startup script: serves every flow and exits if any of them dies.
# Kept as a real file rather than a printf heredoc so it can be read, linted
# and tested (see tests/test_prefect_container.py).
COPY docker/adapters/prefect/start.sh /app/start.sh
RUN chmod +x /app/start.sh

ENTRYPOINT ["/app/start.sh"]
