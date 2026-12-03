# Backend (Python): the research agent, REST for the UI, MCP for client agents

Implements [`docs/backend-spec.md`](../docs/backend-spec.md) v1. Payments (CREEM) live in [`server/`](../server)
and plug in through `app/billing.py` (`charge(user, action)`, spec §11), which allows everything for now.

## Run
```bash
cd backend
uv sync
cp ../.env.example .env      # set ANTHROPIC_API_KEY, KEENABLE_API_KEY, ADMIN_KEY (and PUBLIC_URL when deployed)
uv run python scripts/seed.py "Demo user"     # prints an API key
uv run uvicorn app.main:app --port 8000
```
- UI: `Authorization: Bearer <key>` on every route (spec §10.1). `GET /health` needs none.
- MCP: streamable HTTP at `http://localhost:8000/mcp/?key=<key>` (spec §10.2).
- Offline (no Keenable calls, canned jackets incl. the zio.fi fake sale): `KEENABLE_FAKE=1`.
- Without `KEENABLE_API_KEY`, search and fetch use Keenable's keyless endpoints; Time Machine and monitors need the key.
- Monitors only call back when `PUBLIC_URL` is a public address (`/webhooks/keenable`, Standard Webhooks
  signature checked when `KEENABLE_WEBHOOK_SECRET` is set).

## Tests
`uv run pytest -q`: offline; a scripted stand-in for the model drives the real tools end to end
(first round → note → narrowing → promote → fake-sale verdict → buy frees the monitors), plus the deal rule.

## Layout
| File | What |
|---|---|
| `app/main.py` | one process: REST, `/mcp`, webhook, scheduler |
| `app/api.py`, `app/mcp_server.py` | the two front doors |
| `app/agent/` | system prompt (§7) and the turn: context, tools (§8), `respond` (§9) |
| `app/research.py` | Keenable-backed operations: find candidates, inspect, find offers, Time Machine history, watch |
| `app/deals.py` | the deal rule and fake-sale detection (plain code) |
| `app/tracking.py`, `app/scheduler.py` | webhooks and rechecks → significance → event turns; jobs table |
| `app/services.py`, `app/schema.sql`, `app/db.py` | SQLite data model (§5) |

Measured on the first live turn ("I need a jacket"): 108 s, 12 varied candidates from 6 searches,
29k input and 3k output tokens on Claude Opus 5.5 (effort medium).

Credits: FastAPI, Uvicorn, the Anthropic Python SDK, the MCP Python SDK, APScheduler, httpx, python-dotenv.
