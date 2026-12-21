# ExNodeFactory UI

Control Panel for ExNodeFactory Execution Nodes.

## Features

- **Dashboard**: Monitor Execution Node (ExNode) status and system health
- **Controls**: Execute Unit Operations (device-specific, template-based)
- **Devices**: View and manage device registry
- **Execution Nodes**: Monitor ExNode instances and their states
- **Resources**: Storage locations and resource tracking
- **Tasks**: View execution history
- **Logs**: View device and system logs
- **Admin**: System configuration and settings

## Architecture Alignment

This UI follows the ExNodeFactory architecture (see `docs/ARCHITECTURE.md`):

- **Layer 4**: User Interface - observes and commands Execution Nodes
- Submits requests through Protocol Adapters (REST API)
- Never accesses hardware directly
- Manual control (P1 priority) preempts automated operations

## Tech Stack

- **Vite** - Build tool
- **TypeScript** - Type safety
- **React** - UI framework
- **shadcn/ui** - Component library
- **Tailwind CSS** - Styling
- **TanStack Query** - Data fetching
- **React Router** - Navigation

## Running with Docker

### Network Ports (Standard)

| Service | Port | URL |
|---------|------|-----|
| **UI**  | 8880 | http://localhost:8880 |
| **API** | 8881 | http://localhost:8881 |
| **DB**  | 5432 | postgresql://localhost:5432 |

### Mode A: Full Docker

```bash
# Start db, ui and the api service
docker compose up -d
```

### Mode B: API on the host

For a driver that needs host software or a USB/serial device:

```bash
# Start DB and UI in Docker
docker compose up -d db ui

# Run the API on the host (port 8881), from the repository root
uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881
```

If the UI cannot reach the host API through `host.docker.internal`, point it at
the host's address in the root `.env` and recreate the UI container:
```bash
# .env
EXNODE_UI_PROXY_API_HOST=<host-ip>
EXNODE_UI_PROXY_API_PORT=8881
```

## Local Development

```bash
# Install dependencies
npm install

# Start development server (requires API running)
npm run dev

# Build for production
npm run build

# Run tests
npm test
```

## Configuration

### Docker Mode
The UI proxies `/api/*` requests to the API backend via Nginx.

- Default: `host.docker.internal:8881`. This reaches both a host API and the `api` container, which uses host networking.
- Override with `EXNODE_UI_PROXY_API_HOST` / `EXNODE_UI_PROXY_API_PORT` in `.env`.

**If Admin shows "Database: Disconnected" when the API is running:**  
The UI container may not be able to reach the host API. Ensure:
1. The API is running (the `api` container, or `uvicorn` on the host) and bound to `0.0.0.0:8881`.
2. Docker can reach the host: the UI uses `EXNODE_API_HOST=host.docker.internal` (Windows/Mac). On Linux, `extra_hosts: host.docker.internal:host-gateway` is set in docker-compose.
3. No firewall is blocking port 8881 from the container to the host.  
If the request fails, the Admin page will show "Cannot reach API" with these hints.

### Development Mode
Update the proxy target in `vite.config.ts`:

```typescript
// vite.config.ts
proxy: {
  '/api': {
    target: 'http://localhost:8881',  // Local FastAPI server
    changeOrigin: true,
  },
},
```

## Pages

| Page | Path | Description |
|------|------|-------------|
| Dashboard | `/` | Execution Node status overview |
| Controls | `/controls` | Unit Operation execution (template) |
| Devices | `/devices` | Device registry |
| ExNodes | `/nodes` | Execution Node (ExNode) instances |
| Resources | `/resources` | Storage locations |
| Tasks | `/tasks` | Execution history |
| Logs | `/logs` | Device logs |
| Admin | `/admin` | System settings |

## Customization

### ExNode Type UI Architecture

The UI uses a **registry pattern** to dynamically load ExNode-specific components. Each ExNode Type can register its own:
- Control panels
- Dashboard widgets
- API extensions
- Additional routes

### Adding ExNode-Specific Controls

1. **Create the control component:**

```typescript
// src/pages/controls/IncubatorControls.tsx
export function IncubatorControls() {
  // Your ExNode-specific controls
}
```

2. **Register in the ExNode UI Registry:**

```typescript
// src/exnode-registry/index.ts
import { IncubatorControls } from '@/pages/controls/IncubatorControls';

exnodeUIRegistry.register({
  name: 'incubator',  // Must match backend ExNode Type name
  displayName: 'Incubator',
  ControlsPage: IncubatorControls,
  api: {
    basePath: '/incubator',
    methods: {
      status: () => api.incubatorStatus(),
    },
  },
});
```

### Project Structure

```
ui/src/
├── exnode-registry/           # Dynamic ExNode UI loading
│   ├── index.ts               # Registry + registrations
│   ├── centrifuge.ts          # Centrifuge registration
│   ├── incubator.ts           # Incubator registration
│   └── types.ts               # Type definitions
├── pages/
│   ├── Controls.tsx           # Generic + dynamic loader
│   └── controls/              # ExNode-specific pages
│       ├── IncubatorControls.tsx
│       └── incubator/         # Incubator panel and hooks
└── lib/
    └── api.ts                 # Core API + extensions
```

### Backend Integration

The Python package of an ExNode Type (`src/execution_node/ex_node_types/{name}/`)
holds no UI code. It exposes REST endpoints under `/{name}` (`adapters/rest.py`),
and the UI for that type is its registry entry in `ui/src/exnode-registry/`
plus, if it needs one, a controls page in `ui/src/pages/controls/`.

## License

See repository root for license information.
