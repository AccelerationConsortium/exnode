# Quick Start - Fixing "Bad Gateway" / "Cannot reach API"

## The Problem
The UI shows **"Cannot reach API"** or **HTTP 502 Bad Gateway** because the UI container cannot reach the ExNodeFactory API on the host (port 8881). Backend errors (e.g. missing DB tables) can also cause 502 or "Error fetching devices."

## Step 0: First-time database setup (required once)

If the API logs **`relation "network_pcs" does not exist`** or similar, apply the schema. From the **repository root** (the directory containing `docker-compose.yaml` and the `db/` folder), run:

```bash
cd <path_to_repository_root>
docker compose up -d db
docker exec -i exnode_db psql -U exnode -d exnode < db/01_example_schema.sql
```

In Windows PowerShell, which has no `<` redirection, pipe the file instead:
`Get-Content .\db\01_example_schema.sql -Raw | docker exec -i exnode_db psql -U exnode -d exnode`

Then either use **Admin → Bootstrap** in the UI to create a test PC and device, or apply your own seed file (see `docs/DB_AND_PERSISTENCE.md`). Bootstrap creates a **mock** device: it writes no `configuration.driver`, so the device runs the mock driver. Use a seed file that sets the driver for real hardware.

## Step 1: Start the API on the host

If you run the API in Docker (`docker compose up -d` starts the `api` service), skip to Step 2. Otherwise the API must be running on the host **before** the UI can connect. From the **repository root**, run:

```bash
cd <path_to_repository_root>
uv sync --extra api --extra db
uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881
```

Leave this terminal open (API runs in the foreground). The API listens on `0.0.0.0:8881` so Docker can reach it.

## Step 2: If using Docker UI

If your UI runs in Docker, the container uses `host.docker.internal:8881` to reach the host API. If you still get 502:

### Use the host’s LAN IP instead of host.docker.internal

1. Get your host’s IP address (shown below as `X.X.X.X`):
   ```powershell
   ipconfig | findstr /i "IPv4"
   ```
2. In the project root, create or edit `.env` and set (use your actual IP):
   ```
   EXNODE_UI_PROXY_API_HOST=X.X.X.X
   EXNODE_UI_PROXY_API_PORT=8881
   ```
   > Set `EXNODE_UI_PROXY_API_HOST`/`EXNODE_UI_PROXY_API_PORT` — NOT `EXNODE_API_HOST`.
   > docker-compose feeds those into the UI container's proxy target; a bare
   > `EXNODE_API_HOST` in `.env` is ignored by the UI (see docker-compose.yaml).
3. Restart the UI container so it picks up the new value:
   ```powershell
   docker-compose up -d --no-deps ui
   ```

### Windows Firewall

If 502 persists, allow inbound TCP 8881 so the container can reach the host:

- **Option A**: Run PowerShell as Administrator and add a rule:
  ```powershell
  New-NetFirewallRule -DisplayName "ExNodeFactory API" -Direction Inbound -LocalPort 8881 -Protocol TCP -Action Allow
  ```
- **Option B**: In Windows Defender Firewall, create an inbound rule for TCP port 8881.

## Verify

1. **API is listening:**
   ```powershell
   netstat -ano | findstr :8881
   ```
   You should see `0.0.0.0:8881` or `[::]:8881` LISTENING.

2. **API responds on the host:**
   ```powershell
   Invoke-RestMethod -Uri http://localhost:8881/ready
   ```
   Or open in browser: http://localhost:8881/docs

3. **Refresh the UI** (e.g. http://localhost:8880) and check Admin again.

## Other troubleshooting

- **"Port already in use"**: An earlier API (on the host or the `api` container) still holds port 8881. Stop it, then start the API again.
- **"Docker permission denied"**: Ensure Docker Desktop is running and you have permissions.
