#!/usr/bin/env bash
# =============================================================================
# ExNodeFactory - One-Command Setup and Run (Linux / macOS)
# =============================================================================
# Creates .env, starts the DB, UI and API services in docker-compose.yaml,
# applies schema, and bootstraps a default PC/device when API is reachable.
# No code or manual steps required.
#
# PREREQUISITES (install once):
#   - Docker and Docker Compose: https://docs.docker.com/get-docker/
#
# The `api` service is enabled by default. To run the API on the host instead,
# comment it out in docker-compose.yaml and start uvicorn yourself.
#
# Names and ports come from docker compose, not from this script, so a
# docker-compose.override.yaml or COMPOSE_PROJECT_NAME applies here too:
#   - the database is the `db` service; its user and database are read from it
#   - the UI address is the port compose publishes for `ui`
#   - the API port is the `api` service's EXNODE_API_PORT, else EXNODE_API_PORT
#     from the environment (a host API), else 8881
#
# The bootstrapped device can be set from the environment (defaults shown):
#   EXNODE_BOOTSTRAP_PC_NAME=<this machine's hostname>
#   EXNODE_BOOTSTRAP_DEVICE_NAME=centrifuge-1
#   EXNODE_BOOTSTRAP_DEVICE_TYPE=Centrifuge
#   EXNODE_BOOTSTRAP_DEVICE_CATEGORY=centrifuge
#
# USAGE (from repo root):
#   chmod +x scripts/setup_and_run.sh
#   ./scripts/setup_and_run.sh
#
#   # Skip bootstrap (e.g. you use a seed file)
#   ./scripts/setup_and_run.sh --no-bootstrap
# =============================================================================

set -e
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

SKIP_BOOTSTRAP=false
for arg in "$@"; do
  case "$arg" in
    --no-bootstrap) SKIP_BOOTSTRAP=true ;;
  esac
done

PC_NAME="${EXNODE_BOOTSTRAP_PC_NAME:-$(hostname -s 2>/dev/null || hostname)}"
DEVICE_NAME="${EXNODE_BOOTSTRAP_DEVICE_NAME:-centrifuge-1}"
DEVICE_TYPE="${EXNODE_BOOTSTRAP_DEVICE_TYPE:-Centrifuge}"
DEVICE_CATEGORY="${EXNODE_BOOTSTRAP_DEVICE_CATEGORY:-centrifuge}"

# A variable from a running compose service, or empty when it is not running.
service_env() {
  docker compose exec -T "$1" printenv "$2" 2>/dev/null | tr -d '\r' || true
}

echo ""
echo "============================================"
echo "ExNodeFactory - Setup and Run"
echo "============================================"
echo ""

# -----------------------------------------------------------------------------
# 1. Ensure .env exists
# -----------------------------------------------------------------------------
if [ ! -f .env ]; then
  if [ ! -f env.example ]; then
    echo "[1/6] ERROR: env.example is missing. Restore it from the repository."
    echo "      Do not embed database passwords in scripts; copy env.example to .env and customize."
    exit 1
  fi
  echo "[1/6] Creating .env from env.example..."
  cp env.example .env
  echo "      .env created. For production, change DATABASE_URL credentials; defaults are dev-only."
else
  echo "[1/6] .env already exists."
fi

# -----------------------------------------------------------------------------
# 2. Start database
# -----------------------------------------------------------------------------
echo "[2/6] Starting database container..."
docker compose up -d db
DB_CONTAINER="$(docker compose ps -q db)"
echo "      Waiting for DB to be ready (up to 30s)..."
DB_READY=false
for i in $(seq 1 15); do
  if docker inspect "$DB_CONTAINER" --format '{{.State.Health.Status}}' 2>/dev/null | grep -q healthy; then
    DB_READY=true
    break
  fi
  sleep 2
done
if [ "$DB_READY" = true ]; then
  echo "      Database is up."
else
  echo "      ERROR: the db service did not become healthy. Check: docker compose logs db"
  exit 1
fi
DB_USER="$(service_env db POSTGRES_USER)"
DB_NAME="$(service_env db POSTGRES_DB)"

# -----------------------------------------------------------------------------
# 3. Apply schema
# -----------------------------------------------------------------------------
echo "[3/6] Applying database schema..."
if [ -f db/01_example_schema.sql ]; then
  # Re-running is safe (every statement is IF NOT EXISTS); notices about what
  # already exists are hidden, and a real SQL error stops the script.
  docker compose exec -T -e PGOPTIONS='-c client_min_messages=warning' db \
    psql -q -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" < db/01_example_schema.sql >/dev/null
  echo "      Schema applied."
else
  echo "      WARNING: db/01_example_schema.sql not found. Skipping schema."
fi

# -----------------------------------------------------------------------------
# 4. Start UI (and API if defined in docker-compose)
# -----------------------------------------------------------------------------
echo "[4/6] Starting UI (and API if in docker-compose)..."
docker compose up -d
echo "      Containers are up."

UI_PORT="$(docker compose port ui 8080 2>/dev/null | sed 's/.*://')"
UI_URL="http://localhost:${UI_PORT:-8880}"
API_PORT="$(service_env api EXNODE_API_PORT)"
API_URL="http://localhost:${API_PORT:-${EXNODE_API_PORT:-8881}}"

# -----------------------------------------------------------------------------
# 5. Wait for API if reachable
# -----------------------------------------------------------------------------
echo "[5/6] Waiting for API at $API_URL (up to 45s)..."
API_READY=false
for i in $(seq 1 23); do
  if curl -sf --max-time 3 "$API_URL/ready" >/dev/null 2>&1; then
    API_READY=true
    break
  fi
  sleep 2
done
if [ "$API_READY" = true ]; then
  echo "      API is up."
else
  echo "      API not reachable at $API_URL. If you use a host API, start it and run bootstrap manually (see runbook)."
fi

# -----------------------------------------------------------------------------
# 6. Bootstrap (optional)
# -----------------------------------------------------------------------------
BOOTSTRAP_BODY="{\"pc_name\":\"$PC_NAME\",\"device_name\":\"$DEVICE_NAME\",\"device_type_name\":\"$DEVICE_TYPE\",\"device_type_category\":\"$DEVICE_CATEGORY\"}"
if [ "$SKIP_BOOTSTRAP" = false ] && [ "$API_READY" = true ]; then
  echo "[6/6] Bootstrapping PC '$PC_NAME' and device '$DEVICE_NAME' for discovery..."
  if curl -sf --max-time 10 -X POST "$API_URL/db/bootstrap" \
    -H "Content-Type: application/json" -d "$BOOTSTRAP_BODY" >/dev/null 2>&1; then
    echo "      Bootstrap done. Device discoverable for this PC."
  else
    echo "      WARNING: Bootstrap failed. Run from Admin UI or: curl -X POST $API_URL/db/bootstrap -H 'Content-Type: application/json' -d '$BOOTSTRAP_BODY'"
  fi
else
  if [ "$SKIP_BOOTSTRAP" = true ]; then
    echo "[6/6] Skipping bootstrap (--no-bootstrap)."
  else
    echo "[6/6] Skipping bootstrap (API not ready). Run POST $API_URL/db/bootstrap when API is up."
  fi
fi

# -----------------------------------------------------------------------------
# Done
# -----------------------------------------------------------------------------
echo ""
echo "============================================"
echo "Setup complete. No code or manual steps required."
echo "============================================"
echo ""
echo "  UI:    $UI_URL"
echo "  API:   $API_URL/docs"
echo "  Ready: $API_URL/ready"
echo ""
echo "Open the UI, then use Connect to attach to the device."
echo "To stop: docker compose down  (or: docker compose stop)"
echo ""
