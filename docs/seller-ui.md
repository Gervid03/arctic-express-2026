# Seller side: UI handoff

Everything the web UI (Lovable) needs to build the **seller pages**: sign-up, buying ad credits, managing
offers and the ads dashboard. Shopper screens are in [`api-for-ui.md`](api-for-ui.md), and the conventions there
apply here too (Bearer auth, money in cents, `{"error": {...}}` errors).

## What a seller buys
- **Sponsored deliveries.** €5 buys 100 credits (€0.05 per delivery). One credit = one offer shown to one shopping project. Showing
  the same offer to the same project again is free.
- An offer is only shown when it fits the shopper's project: category or keywords, and the shopper's hard
  requirements (budget, size, shipping country…). Sellers describe **product facts**; they cannot pick shopper
  traits to target.
- **Fairness rules (put them on the page, they are part of our pitch):** offers are always labeled "Sponsored",
  shown in their own row and never mixed into the agent's ranking. Concierge projects never see ads.

## Screens

### 1. Become a seller
Any signed-in human (`POST /api/auth/login`) can open a seller profile.
- `GET /api/sellers/me` → 404 `not_a_seller` means no profile yet: show the sign-up form.
- `POST /api/sellers` `{"name": "Fjell Outlet", "website": "https://fjell.example"}` → 201.

### 2. Buy credits
- Button "Buy 100 deliveries (€5)": `POST /api/sellers/me/checkout` `{}` (or `{"units": 3}` for 300 / €15)
  → `{"payment_id", "checkout_url", "short_url", "amount_cents"}`.
- Open `checkout_url` in a new tab. Test card: `4111 1111 1111 1111`, any future date, any CVC.
- When the seller comes back: `POST /api/billing/payments/:payment_id/sync`, then refetch the dashboard.
- Until the first payment the balance is 0 and offers are not shown to anyone: show "Buy credits to go live".
- Receipts and invoices: "Manage billing" → `POST /api/billing/portal` → `{"portal_url"}` (CREEM's portal).

### 3. Offers
- List: `GET /api/sellers/me/offers` → `{"offers": [Offer]}`
- Create: `POST /api/sellers/me/offers`
  ```json
  {
    "title": "Fjell Arctic Parka", "url": "https://fjell.example/parka", "price_cents": 11900,
    "category": "jacket", "keywords": ["parka", "winter"], "discount_note": "-20%",
    "attributes": { "warmth": "arctic", "color": "blue", "waterproof": true, "sizes": ["M", "L"], "ships_to": ["FI", "SE"] }
  }
  ```
  Required: `title`, `url` (absolute), `price_cents` (positive integer). Form tips:
  - `category`: a dropdown (jacket, boots, laptop…). `keywords`: chips.
  - `attributes`: key/value rows. Explain "facts about the product, not about who should see it". A missing fact
    means the offer is skipped for shoppers who made that field a hard requirement, so more facts = more reach.
- Pause / resume: `PATCH /api/sellers/me/offers/:id` `{"active": false | true}`
- Edit price or note: `PATCH ... {"price_cents": 10900, "discount_note": "-25%"}`. Editing `attributes` resets
  verification to `unverified`.
- Verification badge per offer (`verificationStatus`): `unverified` (grey), `verified` (green, price checked
  against the shop page), `rejected` / `stale` (red/amber: "the price on your page doesn't match").
  Today every offer stays `unverified`: the price check (Keenable) is not wired in yet, so the badge can be grey only.

### 4. Ads dashboard
`GET /api/sellers/me/dashboard`, one call for the whole page:
```json
{
  "seller": { "name": "Fjell Outlet", "status": "active", "balance_credits": 99, "credits_per_delivery": 1 },
  "totals": { "deliveries": 1, "credits_spent": 1, "active_offers": 1, "reach_now": 1 },
  "offers": [{ "id": "off_...", "title": "Fjell Arctic Parka", "category": "jacket", "price_cents": 11900,
               "active": true, "deliveries": 1, "credits_spent": 1, "last_delivery_at": "...", "matching_projects_now": 1 }],
  "by_category": [{ "category": "jacket", "offers": 1, "deliveries": 1 }],
  "demand": [{ "category": "jacket", "projects": 3, "avg_budget_cents": 15000 }],
  "ledger": [{ "side": "debit", "amount": 1, "created_at": "...", "transaction_id": "cct_..." },
             { "side": "credit", "amount": 100, "created_at": "...", "transaction_id": "cct_..." }],
  "ledger_source": "creem"
}
```
Suggested layout:
- **KPI tiles:** balance (credits, and €: `balance_credits × €0.05`), deliveries, credits spent, reach now.
- **Offers table:** title, category, price, active toggle, deliveries, last delivery, "matches N shoppers now".
  `matching_projects_now: 0` → hint "add facts or lower the price to reach more shoppers".
- **Demand chart:** bars per category (`demand[].projects`), with the average budget as a label. Shows sellers what
  people are shopping for (anonymized counts only).
- **Ledger:** list from CREEM's credit ledger, green `credit`, red `debit`. `ledger_source: "local"` means CREEM
  could not be reached and the list comes from our own records.
- **Banner:** `seller.status: "out_of_credits"` → "Your offers are paused: buy credits" (screen 2).

### 5. Preview: how shoppers see an offer
Optional but nice for the demo. In a shopper's project, sponsored offers come back separately from candidates
(`GET /api/projects/:id/candidates` → `sponsored[]`):
```json
{ "id": "off_...", "sponsored": true, "label": "Sponsored", "sponsor": "Fjell Outlet",
  "title": "Fjell Arctic Parka", "price_cents": 11900, "discount_note": "-20%",
  "match_score": 0.8, "matched": ["warmth", "color"], "reason": "...",
  "verification": { "status": "verified", "verified_at": "...", "source_url": "..." } }
```
Render it as its own "Sponsored" row under the ranked list, with the label and sponsor always visible.

## Errors to handle
| Status / code | Where | Show |
|---|---|---|
| 404 `not_a_seller` | any `/sellers/me*` | the sign-up form |
| 400 `invalid_request` | create / edit offer | the `message` next to the form |
| 404 `not_found` | edit offer | "Offer not found" |
| 403 `human_required` | billing portal with an agent key | sellers use a human key |

## Try it locally
```bash
cd server && npm install && npm run dev   # fake CREEM mode without a key: "Pay (test)" page instead of CREEM
```
Then: log in → `POST /api/sellers` → `POST /api/sellers/me/checkout` → pay on the test page → create an offer →
as another user, create a project like "warm jacket under 150" → the seller dashboard shows 1 delivery.
