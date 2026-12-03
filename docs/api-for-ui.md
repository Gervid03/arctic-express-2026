# Server API for the UI

Everything the web UI (Lovable) needs from the backend in `server/`. The MCP server exposes the same features to
agents, so anything the UI can do, an agent can do too.

## Run the backend

```bash
cd server
npm install
cp .env.example .env
npm run dev            # http://localhost:8787
```

- Without a CREEM key the server runs in **fake mode**: checkout links open `/dev/checkout/:id`, where
  "Pay (test)" behaves like a real payment. Good for building the UI offline.
- The shopping agent and the price tracker are stubs until Part 1 and Part 2 are plugged in. The stub agent
  understands English, e.g. "warm winter jacket under 150, blue".
- CORS is open (`*`), so the Lovable app can call it directly.

## Conventions

- **Auth:** `Authorization: Bearer <api_key>` on every `/api/*` call except login, register, claim and pricing.
- **Money:** integers in cents (`price_cents: 14500` = €145.00) with a `currency` field.
- **Errors:** always `{"error": {"code": "...", "message": "...", ...}}`. Show `message` to the user.
- **402 = upgrade needed.** The body has `options[]`: show one button per option (see "Paywall" below).

## Screens and endpoints

### Sign-in
`POST /api/auth/login` `{"email": "a@b.c"}` → `{"account_id", "api_key"}`. Demo only: email, no password.
Store `api_key` and send it on every call.

### Header: plan, slots, wallet
`GET /api/me`
```json
{
  "account": { "plan": "plus", "plan_name": "Plus", "plan_slots": { "scout": null, "hunter": 3, "concierge": 0 } },
  "slots": { "total": {...}, "used": { "scout": 1, "hunter": 2, "concierge": 0 }, "free": { "scout": null, "hunter": 1, "concierge": 0 } },
  "actor": "human"
}
```
`null` means unlimited. `GET /api/wallet` → `{"balance_credits", "agent_spend_limit_per_project", ...}`.

### Projects grid
- `GET /api/projects` → `{"projects": [Project]}`
- `POST /api/projects` `{"title", "request"?, "tier"?: "scout"|"hunter"|"concierge", "pay_with"?: "slot"|"wallet"}`
  → `Project` (201). No free slot → 402 `slot_unavailable`.
- Archive (frees the slot): `PATCH /api/projects/:id` `{"status": "archived"}`

`Project` (main fields):
```json
{
  "id": "prj_...", "title": "Winter jacket", "category": "jacket", "status": "active",
  "tier": "hunter", "tier_source": "slot" | "pass", "slot_tier": "hunter", "purchased_tier": null, "pass": null,
  "conditions": { "hard": { "max_price_cents": 15000, "warmth": "arctic" }, "soft": { "color": "blue" } },
  "entitlements": { "maxCandidates": 30, "priceHistoryDays": 90, "tracking": {...}, "sponsoredSlots": 1, ... }
}
```
Show `tier` as a badge. `conditions` are the extracted preferences (filter chips).
They may also include `intent` (priorities and purchase context), `avoid` (excluded product traits), and
`ad_preferences` (`enabled`, `only_verified`, `only_verified_discounts`, `blocked_sellers`,
`blocked_attributes`). These controls are per project and apply before a seller is charged.

### Project page: chat
- `POST /api/projects/:id/chat` `{"message": "warm jacket under 150, blue"}`
- Answer a structured question: `{"answers": {"warmth": "arctic"}}`
- Response:
```json
{
  "reply": "Found 4 jackets that fit. Best match: ...",
  "questions": [{ "id": "warmth", "text": "How warm does it need to be?", "type": "single_choice", "options": ["light", "medium", "arctic"] }],
  "conditions": { "hard": {...}, "soft": {...} },
  "tier": "scout",
  "candidates": [Candidate],
  "sponsored": [Sponsored]
}
```
Render `questions` as quick-reply buttons; clicking sends `answers`.
- History: `GET /api/projects/:id/messages`

### Candidates panel
`GET /api/projects/:id/candidates` → `{"tier", "candidates": [Candidate], "sponsored": [Sponsored]}`

`Candidate`:
```json
{
  "id": "cand_...", "title": "Fjell Insulated Parka", "brand": "Fjell", "site": "fjellwear.example",
  "url": "https://...", "image_url": null, "price_cents": 14500, "currency": "EUR",
  "attributes": { "warmth": "arctic", "color": "blue", "waterproof": true },
  "score": 0.83, "reason": "blue as you wanted, €5 under budget",
  "matched": ["max_price_cents", "warmth", "color"], "violated": [],
  "status": "active", "sponsored": false,
  "tracking": { "active": true, "target_price_cents": 12000 },
  "provenance": { "source_url": "https://...", "captured_at": "2026-12-03T12:00:00Z" }
}
```
- Reject / restore: `PATCH /api/candidates/:id` `{"status": "rejected" | "active"}`

**Sponsored offers must look different:** always show the `label` ("Sponsored") and `sponsor`, and keep them in
their own row, never mixed into the ranked list. This is our fairness promise in the pitch.
```json
{ "id": "off_...", "sponsored": true, "label": "Sponsored", "sponsor": "Fjell Outlet", "title": "...", "price_cents": 11900, "url": "...", "discount_note": "-20%", "match_score": 0.88, "matched": ["max_price_cents", "warmth", "color"], "not_matched": [], "violated": [], "reason": "Matches max_price_cents, warmth, color.", "verification": { "status": "unverified", "verified_at": null, "source_url": null } }
```
Sponsored products are checked against the same structured preferences as organic candidates. All hard conditions
and `avoid` rules must pass. Soft preferences and `intent.priority` order the paid slots; money never changes the
organic ranking. At most one offer per seller appears in a response.

### Price chart (per candidate)
`GET /api/candidates/:id/history?days=90`
```json
{
  "summary": { "current_cents": 14500, "min_cents": 10900, "max_cents": 15900, "avg_cents": 13800, "verdict": "good_time_to_buy" | "average" | "wait" },
  "snapshots": [{ "price_cents": 14900, "currency": "EUR", "captured_at": "...", "source": "time_machine" | "live" | "agent", "source_url": "..." }]
}
```
Scout projects get 402 `payment_required` here: show the paywall instead of the chart.

### Tracking and alerts
- Track: `POST /api/candidates/:id/track` `{"target_price_cents": 12000}` (hunter+, else 402)
- Stop: `DELETE /api/candidates/:id/track`
- "Check now" button (demo): `POST /api/projects/:id/recheck` → `{"checked", "changes": [{ "type": "price_drop" | "target_reached", "title", "before_cents", "after_cents", "drop_percent" }]}`
- Notifications: `GET /api/notifications?unread=true`, mark read `POST /api/notifications/:id/read`

### Activity feed (human vs agent)
`GET /api/projects/:id/activity` → `{"activity": [{ "actor": "human" | "agent" | "system", "summary", "created_at" }]}`.
Show a 🤖 badge for `agent`. This is the "agent parity" moment in the demo.

### Connect an agent (button on a project or settings)
`POST /api/api-keys` `{"actor": "agent", "label": "Claude"}` →
`{"api_key", "mcp": {"url": "http://localhost:8787/mcp", "header": "Authorization: Bearer ..."}}`. Show both with
copy buttons. Agent docs for the human: `/SKILL.md`.

### Paywall (any 402)
```json
{ "error": { "code": "payment_required" | "slot_unavailable" | "wallet_empty" | "insufficient_credits",
  "message": "...", "required_tier": "hunter",
  "options": [
    { "method": "slot", "description": "...", "call": { "method": "POST", "path": "/api/projects/prj_1/slot", "body": { "tier": "hunter" } } },
    { "method": "wallet", "cost_credits": 20, "cost_credits_90_days": 40, "call": {...} },
    { "method": "checkout", "price_cents": 200, "call": { "method": "POST", "path": "/api/projects/prj_1/checkout", "body": { "tier": "hunter", "term_days": 30 } } },
    { "method": "subscription", "call": { "method": "POST", "path": "/api/billing/checkout", "body": { "product": "plan_plus_monthly" } } }
  ] } }
```
Render one button per option; clicking performs `call` as is. For `wallet` and `checkout`, offer a 30 / 90 day
toggle and set `term_days` in the body. Scout passes are wallet-only (too small for a card payment), so a scout
paywall has no `checkout` option, and `POST /api/projects/:id/checkout` with scout returns 400 `use_wallet`.

### Project passes (one project, 30 or 90 days)
- Instantly with wallet credits: `POST /api/projects/:id/purchase` `{"tier": "hunter", "term_days": 30 | 90}`
  → `{"charged_credits", "active_until", "project"}`. Add `"extend": true` to add days to an active pass of the same tier.
- By card: `POST /api/projects/:id/checkout` `{"tier", "term_days"}` → `{"payment_id", "checkout_url", "short_url"}`, then sync as below.
- Prices: `GET /api/pricing` → `tiers[].passes[]` (`term_days`, `credits`, `price_cents`).
- `Project.pass` = `{"tier", "until", "active"}`: show "Hunter until 2 Jan" and an "Extend" button. When `active` is
  false the project is back on its slot tier.

### Plans and checkout
- Pricing page: `GET /api/pricing` (tiers, plans with slots, credit prices).
- Start a checkout: `POST /api/billing/checkout` `{"product": "plan_plus_monthly" | "plan_pro_monthly" | "wallet_credits_100", "credits"?: 200}`
  (wallet: `credits` is any multiple of 100, €10 per 100; offer 100 / 200 / 500 buttons and a custom amount)
  → `{"payment_id", "checkout_url", "short_url", "amount_cents"}`. Open `checkout_url` in a new tab.
  `short_url` (e.g. `http://localhost:8787/c/k3x9m2p`) goes to the same checkout: use it wherever a link is shown
  as text or copied (a "Copy payment link" button, a QR code). It expires after 24 h; `GET /api/billing/payments/:id`
  shows its click count under `link`.
  First-time Plus checkouts also return `"trial_days": 7, "due_today_cents": 0`: show "7 days free" on the button.
  During the trial `GET /api/me` has `account.plan_status: "trialing"` (the plan works as normal).
- When the user comes back: `POST /api/billing/payments/:payment_id/sync`, then refetch `/api/me` and `/api/wallet`.
  (Webhooks do this automatically when the server has a public URL; sync covers local dev.)
- Change plan (prorated): `POST /api/billing/plan/change` `{"plan": "plus" | "pro"}`. Cancel: `POST /api/billing/plan/cancel`.
- "Manage billing" button (invoices, card, cancel): `POST /api/billing/portal` → `{"portal_url"}`, open it in a new tab.
  409 `no_customer` until the account has paid something; hide the button then.
- Agent spend limit (humans only): `PATCH /api/wallet` `{"agent_spend_limit_per_project": 100}`.
- Test card: `4111 1111 1111 1111`, any future date, any CVC.

### Seller page
Full seller handoff (screens, layout, errors): [`seller-ui.md`](seller-ui.md).

- Become a seller: `POST /api/sellers` `{"name": "Fjell Outlet", "website"?}`
- Profile and balance: `GET /api/sellers/me` → `{"name", "status", "balance_credits", "credits_per_delivery"}`
- Buy credits (€5 / 100 deliveries): `POST /api/sellers/me/checkout` → `{"payment_id", "checkout_url"}`
- Offers: `GET /api/sellers/me/offers`, `POST /api/sellers/me/offers`
  `{"title", "url", "price_cents", "category": "jacket", "keywords": ["parka"], "attributes": {"warmth": "arctic", "color": "blue", "waterproof": true, "ships_to": ["FI", "SE"]}, "discount_note"?: "-20%"}`
  Sellers provide objective product facts, not user-targeting traits. Missing facts fail matching when the shopper
  made that field a hard requirement. Updating `attributes` resets verification to `unverified`.
- Demand (anonymized): `GET /api/sellers/demand` → `[{ "category", "projects", "avg_budget_cents" }]`
- Pause / edit an offer: `PATCH /api/sellers/me/offers/:id` `{"active": false}`

### Seller ads dashboard
`GET /api/sellers/me/dashboard`, one call for the whole page:
```json
{
  "seller": { "name": "Fjell Outlet", "status": "active", "balance_credits": 99 },
  "totals": { "deliveries": 1, "credits_spent": 1, "active_offers": 1, "reach_now": 1 },
  "offers": [{ "id": "off_...", "title": "...", "category": "jacket", "price_cents": 11900, "active": true,
               "deliveries": 1, "credits_spent": 1, "last_delivery_at": "...", "matching_projects_now": 1 }],
  "by_category": [{ "category": "jacket", "offers": 1, "deliveries": 1 }],
  "demand": [{ "category": "jacket", "projects": 3, "avg_budget_cents": 15000 }],
  "ledger": [{ "side": "debit", "amount": 1, "created_at": "...", "transaction_id": "cct_..." },
             { "side": "credit", "amount": 100, "created_at": "...", "transaction_id": "cct_..." }],
  "ledger_source": "creem"
}
```
Suggested layout: KPI tiles from `seller` + `totals`, an offers table, a demand bar chart, and the ledger as a
list (green credit, red debit). `status: "out_of_credits"` → show a top-up banner (`POST /api/sellers/me/checkout`).

## Full reference
- `GET /openapi.json` lists every route.
- `server/README.md` covers architecture, payments and setup.
