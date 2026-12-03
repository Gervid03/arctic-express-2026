# ShopScout: a personal shopping agent (working prototype)

One server, two front doors, one shared core:

```
                    services.py  (all logic: offers, deal checks, projects, scoring, tracking)
                   /      |       \
   MCP tools (/mcp)   Web UI + chat agent (/, /api/*)   Scheduler jobs
        │                    │                              │
 Shopper's own AI      your agent: Claude, or the        project refresh +
 (Claude, ChatGPT…)    offline demo agent                price snapshots
                             │
                    Keenable: search · fetch · Time Machine · monitors (+ webhook)
```

## Run it in 1 minute (offline, no keys)

```bash
pip install -r requirements.txt
KEENABLE_FAKE=1 SCHEDULER=1 python server.py
# open http://localhost:8000
```

Offline mode uses a fake catalog (sneakers, hiking boots, jackets from about 15 stores) and a
rule-based demo agent. Switch shoppers (Alice and Bob) in the sidebar.

**Demo script:**
1. Chat: *"I need a jacket"*. The agent asks 2 questions.
2. *"For the city, warm and recycled please, max 200"*. It starts a project with 5 ranked candidates.
3. *"Is the Rains one at Zalando a real deal?"* → **No real saving**: the "was" price was never charged.
4. **Open project** shows the score, the reasons for each score, and the stores side by side.
5. **Track** an item, then go to **Alerts** and press *Simulate price drop*. The alert and the red badge appear.
6. Copy the MCP link (sidebar), add it to Claude and ask *"How's my jacket project?"*. It's the
   same project and the same ranking, through the other door.

## Run it for real

```bash
cp .env.example .env     # set KEENABLE_API_KEY, ANTHROPIC_API_KEY, PUBLIC_URL; KEENABLE_FAKE=0
python scripts/check_keenable.py     # confirms search, fetch, Time Machine and monitors work for your key
ngrok http 8000                      # put the https URL in PUBLIC_URL
python server.py
```

- With `ANTHROPIC_API_KEY`, the web chat uses Claude with tool use (`agent.py`), calling the same
  functions as the MCP tools. Without it, the offline demo agent answers.
- Shoppers use `https://<PUBLIC_URL>/?key=<their key>` (web) or
  `https://<PUBLIC_URL>/mcp?key=<their key>` (their own AI). Shoppers are in `users.json`.
- Turn off demo helpers in production: `KEENABLE_FAKE=0`, `DEMO_TOOLS=0`.

## Files

| File | What it does |
|---|---|
| `services.py` | **The core.** Profile, offers, deal check, projects, scoring, tracking, scheduler jobs |
| `server.py` | MCP tools (16), REST API (`/api/*`), web UI route, Keenable webhook |
| `agent.py` | Web chat agent: Claude tool-use loop, plus the offline demo agent |
| `market.py` | Keenable-based market logic: offer extraction, price history, deal verdict |
| `keenable_client.py` | Keenable REST client with retries and a disk cache |
| `scheduler.py` | Background jobs: refresh projects every 6 h, price snapshots every hour |
| `store.py` | SQLite: users, projects, candidates, price points, trackers, alerts, chats |
| `ui/index.html` | Web app: Chat, Projects (ranking and store comparison), Alerts, Profile with MCP link |
| `tests/` | Fake Keenable API, unit tests, MCP simulation, web API test, Claude-loop test |
| `scripts/` | `check_keenable.py`, `prewarm.py` (cache demo data), `replay_webhook.py` |

## How the ranking works (`services.score`)

| Signal | Points |
|---|---|
| Cheaper relative to budget | up to +35 |
| Rating, damped by review count (a 5.0 from 3 reviews ≈ 4.1) | up to +25 |
| Price history: real deal +20 · decent +10 · normal +5 · no real saving −10 | |
| Favourite brand | +10 |
| Each must-have quality found (warm, recycled…) | +6 |
| Out of stock | −30 |

Every point comes with a readable reason, and the UI shows them.

## Tests

```bash
python tests/test_market.py          # parsing, history, deal verdicts
python tests/test_claude_agent.py    # Claude tool-use loop (stand-in client)
python tests/test_api.py             # web door: chat conversation, projects, alerts, isolation (20 checks)
python tests/simulate.py             # MCP door: 19-turn, 2-shopper simulation (21 checks)
```

## Not built yet (from the sketch)
- **Seller side:** a dashboard for shops to compare their prices with rivals'. It can reuse
  `market.find_offers` and `price_history`.
- Real auth (OAuth or magic links instead of `?key=`), Postgres, and photo-based search.

## Agent wallets (Creem)

Each ShopScout agent spends from its own Creem customer-credit account:

| Agent | Pays for |
|---|---|
| `research-agent` | searches, page reads and deal checks for shoppers (chat, web, MCP) |
| `refresh-agent` | the scheduled re-ranking of every project |
| `tracking-agent` | price monitors and price snapshots |

Every paid Keenable call is debited with Keenable's real cost (`usage.cost`, USD → EUR at
`USD_EUR_RATE`), labelled `agent:category:task`, e.g. `research-agent:keenable_search:proj_12`.
Amounts are micro-euros (1,000,000 = €1) because a single call costs less than a cent.
Debits are queued locally and posted to Creem every 30 s with idempotency keys. At 50 % and 80 %
of the budget an alert is raised. At 100 %, or on a spending spike, the wallet is frozen and
that agent's calls are refused until it is topped up or unfrozen. A daily job copies balances
and entries from Creem into `shopscout.db`.

Setup (test mode first):
1. In `.env`: `CREEM_API_KEY=creem_test_…`, `WALLETS=1`, `CREEM_AGENT_EMAIL=ops+{agent}@yourcompany.com`, `AGENT_BUDGETS`.
2. `python scripts/setup_creem.py --check`, then `python scripts/setup_creem.py`.
3. Open `/budgets` with `ADMIN_KEY`: balances, budget used, daily spend, spend by category,
   cost per result, freeze/unfreeze, top-ups and budget moves between agents.
4. Optional: add a Creem webhook to `PUBLIC_URL/creem-webhook` and set `CREEM_WEBHOOK_SECRET`.

A live key (`creem_…` without `test_`) is ignored unless `CREEM_ALLOW_LIVE=1`.
Tests: `python -m pytest tests/test_wallets.py -q`.
