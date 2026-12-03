# Truesale

> Shopping research that knows a real deal from a fake one: for people and their AI agents.

NS27 Arctic Express Hackathon · Ground Hack, 3 December 2026 · Main track: Keenable × CREEM · Team: <names>

<!-- This README doubles as the submission draft. Due 18:00: the 2-minute YouTube video, a short description,
and this repo, public. Planning notes live in docs/. -->

## The problem

## What it does

## Demo
- Video (2:00): <YouTube link>
- Live demo: <link>

## How CREEM and Keenable are used
<!-- A judging criterion on its own (20/100): show that both are central, not a side feature. -->
- **CREEM:**
- **Keenable:**

## Who pays, and how much
<!-- Business logic (20/100): the buyer, the price, why the price makes sense. -->

## How it works
Two servers, one demo:
- **`backend/`** (Python, FastAPI): the research agent (Claude Sonnet 5.5 with tools over Keenable search, page reads,
  Time Machine and monitors), the shopper web app at `/`, the seller page at `/seller`, and MCP at `/mcp` so anyone's
  own AI agent can use the same service. Spec: [`docs/backend-spec.md`](docs/backend-spec.md).
- **`server/`** (TypeScript, Hono): plans, wallet, project passes, sellers' ad credits and CREEM checkouts. It matches
  sponsored offers to projects and charges one credit per delivery. Docs: [`docs/api-for-ui.md`](docs/api-for-ui.md),
  [`docs/seller-ui.md`](docs/seller-ui.md).

## Run it
**Live prototype, no setup: http://135.181.63.194** → press **Start** (no key, no sign-up form).
Seller side: http://135.181.63.194/seller (any email; `seller@demo.test` is the demo seller with credits and offers).
Your own agent: the shopper app shows your MCP link (streamable HTTP) in the sidebar; add it to Claude or any MCP client.
It runs on a Verda CPU instance in Helsinki. Payments use CREEM's test mode. To keep a public link from draining our
API credits there are demo limits: 40 messages per person per day.

**On your laptop**, from a fresh clone (the keys are not in the repo: ask the team). Needs [uv](https://docs.astral.sh/uv/) and Node.js 22+:
```bash
cp .env.example backend/.env   # fill in ANTHROPIC_API_KEY and KEENABLE_API_KEY (ask in the team chat)
uv run demo.py                 # installs, starts both servers, seeds a demo seller, prints your link
```
It prints a shopper link with your key, the seller page (sign in as `seller@demo.test`) and your MCP URL.
Payments run in CREEM's fake mode unless `CREEM_API_KEY` is set: "Pay (test)" behaves like a real payment.

**Demo script:**
1. http://135.181.63.194 → Start → "christmas socks, wool, under 40 euros, ships to Finland". The agent maps the options with example
   links first, and saves real candidates once the search is narrow.
2. React with 👍/👎 or a note in your own words; send a message. It reads reactions as evidence, not rules.
3. A product card → offers across shops, the Time Machine price chart and the verdict (real drop or fake sale).
4. The **Sponsored** row under the candidates: the demo seller's offer, labeled, never ranked with the rest.
5. `/seller` → that delivery cost the seller one credit; demand by category; buy more credits through CREEM.
6. Connect your own agent: paste the MCP URL into Claude, ask it to shop.

Offline tests: `cd backend && uv run pytest -q` · `cd server && npm test`.

## Built with
<!-- The rules require crediting open-source libraries, APIs and pre-trained models. -->
- [CREEM](https://creem.io): payments, Merchant of Record
- [Keenable](https://keenable.ai): web search and fetch for agents, Time Machine, page monitors
- [Claude](https://www.anthropic.com) (Anthropic API, Claude Sonnet 5.5): the research agent
- [Verda](https://verda.com): hosting (CPU instance, Helsinki)
- Python: FastAPI, Uvicorn, the Anthropic Python SDK, the MCP Python SDK, APScheduler, httpx, python-dotenv
- TypeScript: see `server/package.json`

## Team

## License
MIT, see [LICENSE](LICENSE).
