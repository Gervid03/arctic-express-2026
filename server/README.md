# Arctic Express server: API, payments, MCP (Part 3)

REST API + MCP server + CREEM billing for the shopping-research marketplace.
Part 1 (shopping agent / Keenable) and Part 2 (price tracker / Time Machine) plug in over HTTP;
until they exist, built-in stubs return realistic data so the UI and demos work.

## Run

Requires Node.js 22+.

```bash
npm install
cp .env.example .env
npm run dev          # http://localhost:8787
npm test
```

With no CREEM key the server runs in **fake mode**: checkout links open `/dev/checkout/:id`,
where "Pay (test)" emits the same webhooks CREEM would. No accounts or network needed.

## Architecture

```
web UI ──REST──┐                     ┌─> Part 1 agent  (AGENT_URL)   ─> Keenable
               ├─> API (Hono) ───────┼─> Part 2 tracker (TRACKER_URL) ─> Keenable / Time Machine
agents ──MCP───┘    │  entitlements  └─> CREEM (checkouts, subscriptions, customer credits)
                    └─> Postgres (PGlite locally, Supabase in prod)
```

- `src/domain/entitlements.ts`: the only place tiers, plans and prices are defined.
- `src/http/app.ts`: REST routes. `src/mcp/server.ts`: MCP tools call the same routes.
- `src/billing/`: CREEM gateway (live + fake), product catalog, webhook processing.
- `src/services/`: projects, wallet, sellers, tracking, billing, accounts.
- `src/integrations/`: contracts and stubs for Part 1 and Part 2.

## Who pays how

A **project tier** (scout / hunter / concierge) is what one project can do.
A **plan** (Basic / Plus / Pro) is how many projects of each tier a human can have open at once (slots).

| Plan | Price | Scout | Hunter | Concierge |
|---|---|---|---|---|
| Basic | €0 | 3 | – | – |
| Plus | €2.99/mo | unlimited | 3 | – |
| Pro | €7.99/mo | unlimited | 10 | 3 |

A higher slot can host a lower tier. Archiving a project frees its slot. On a downgrade, the newest
projects are moved down until everything fits. Plus starts with a **7-day free trial** on the first
subscription (CREEM `trial_period_days`).

**Project passes** (one-time, no subscription): one tier for one project for 30 or 90 days. A project is
an instance, so it is not billed monthly; when the pass ends the project falls back to its slot tier.

| Pass | 30 days | 90 days |
|---|---|---|
| Scout | €0.50 (5 credits), wallet only | €1 (10), wallet only |
| Hunter | €2 (20) | €4 (40) |
| Concierge | €5 (50) | €10 (100) |

Pay by card (`POST /api/projects/{id}/checkout`) or instantly from the wallet
(`POST /api/projects/{id}/purchase`). Upgrading an active pass charges the difference and starts a new term;
`"extend": true` adds days to the same tier.

**How the prices were set.** Keenable bills $4 per 1,000 searches or page reads; Monitors are free (up to 100
active). A chat turn is about one search plus eight page reads. Typical use per project: scout ~45 requests
(≈ €0.17), hunter ~200 (≈ €0.75, incl. Time Machine history), concierge ~600 (≈ €2.20), with tracking running on
Monitors. CREEM takes 3.9% + ~€0.37 per card payment and has a €1 minimum, so scout passes are wallet-only and
small purchases are cheaper through one wallet top-up. 90 days costs 2× because the search cost is up front.
The worst case (every search budget used, tracking by polling) costs more than the price: budgets are caps, not
the expected use.

**CREEM products:** `plan_plus_monthly`, `plan_pro_monthly` (subscriptions), `wallet_credits_100`
(€10 per 100 credits, bought in any multiple via CREEM `units`), six `project_{tier}_{30|90}d` passes and
`seller_credits_100`.

Humans manage invoices, the card and cancellation in **CREEM's customer portal**
(`POST /api/billing/portal`). Sellers get an **ads dashboard** (`GET /api/sellers/me/dashboard`):
balance, deliveries and spend per offer, current reach, demand by category, and the ledger read straight
from CREEM's customer-credits entries.

| Customer | How | CREEM feature |
|---|---|---|
| Humans | Plan slots (above). | Subscriptions, free trial, upgrades with proration, customer portal |
| Humans and agents | Project passes (above), by card or wallet credits (1 credit = €0.10). A human tops up the wallet in multiples of 100 credits and sets a per-project spend limit for agents. | One-time checkout, `units`, customer credits |
| Sellers | €5 per 100 sponsored deliveries: 1 credit per (offer, project), labeled "Sponsored", never mixed into the ranking, never shown to concierge. | One-time checkout + customer credits (+ ledger entries for the dashboard) |

Sponsored products are screened by the shopper's agent before delivery. Seller-provided product facts are checked
against each project's hard requirements, weighted soft preferences, intent priorities, exclusions and ad controls.
Hard failures are never shown or charged. Matching ads expose their score and reasons, rotate fairly, and are
limited to one result per seller. Sellers can buy placement, but never the organic ranking.

Effective project tier = `max(slot tier, tier bought with credits)`.

Tracking limits keep costs bounded: hunter checks daily for 14 days (≤ 5 items), concierge twice a day
for 60 days (≤ 10 items). Prices are hypotheses until Keenable costs are measured.

## Agent friendliness

- Discovery: `/llms.txt`, `/SKILL.md`, `/openapi.json`, `/api/pricing`, MCP at `/mcp`.
- Keyless onboarding: `POST /api/agents/register` returns an API key and a `claim_url` for the human.
- Structured errors: `{"error":{"code","message",...}}`. Locked features return **402** with
  `required_tier` and `options` (wallet purchase or checkout link).
- Structured clarifying `questions` the calling agent can answer via `answers`.
- Provenance on every price (`source_url`, `captured_at`).
- Signed callbacks to agents on price drops (`X-AE-Signature`, HMAC-SHA256).
- Idempotent purchases (`Idempotency-Key`, or per project state: a retry never charges twice).
- Activity log marks each action as human, agent or system.
- Agents can't raise their own spend limit, change plans or issue keys (`human_required`).
- Every checkout also returns a `short_url` (`/c/k3x9m2p`): easy for an agent to paste in chat, send by SMS or
  read out. No look-alike characters, 24 h expiry, clicks counted (`GET /api/billing/payments/{id}` → `link`),
  and it shows "Already paid" once the checkout is done. CREEM's own short links have no API, so we issue our own.

## CREEM setup (real sandbox)

```bash
npm run creem:setup -- --sandbox   # keyless test sandbox; writes key to .env, prints claim URL
# or put CREEM_API_KEY=creem_test_... in .env and run: npm run creem:setup
creem listen --forward-to http://localhost:8787/api/webhooks/creem   # local webhooks
```

Claim the sandbox store within 7 days (`.creem-claim.json`) or the key is deleted.

## Contracts for Part 1 and Part 2

- Agent: `POST {AGENT_URL}/chat`, body `AgentChatInput` → `AgentChatOutput` (`src/integrations/agent.ts`).
- Tracker: `POST {TRACKER_URL}/history` and `/recheck` (`src/integrations/tracker.ts`).

## Missed webhooks

`POST /api/billing/payments/{id}/sync` pulls the checkout from CREEM and fulfils it if paid. Use it when
webhooks cannot reach the server (local dev) or arrive late. A payment is fulfilled only once.

## Not done yet

- Real auth for humans (`/api/auth/login` is email-only, for the demo).
- Rate limiting.
- Webhooks from a public URL (locally, payments are fulfilled through the sync endpoint).

Verified against CREEM test mode on 3 Dec: product setup, wallet top-up (credit 200), Plus subscription,
seller credits (credit 100), a sponsored delivery (debit 1), an agent tier purchase (debit 30), plus→pro
upgrade, the customer portal link, the ledger entries and a checkout with a 7-day trial.
