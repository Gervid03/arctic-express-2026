# CREEM cheat sheet

CREEM is a **Merchant of Record** for SaaS and digital products: it is the legal seller, and handles payments,
VAT/GST in 190+ countries, chargebacks and payouts. We integrate over the API. Read on 3 Dec 2026 from
docs.creem.io (full docs for agents: `scripts/fetch-docs.sh` → `vendor-docs/creem-llms-full.txt`; any docs URL
with `.md` appended returns raw markdown; the agent guide is https://creem.io/SKILL.md).

## Start in one call, no account
```bash
curl -s -X POST https://test-api.creem.io/v1/sandboxes -H "User-Agent: arctic-express/0.1"
# → {"apiKey":"creem_test_...","storeId":"sto_...","claimToken":"creem_claim_...","claimUrl":"https://creem.io/claim","expiresAt":"<+7 days>"}
```
- No API key, no signup: you get a **test store and a `creem_test_` key**. Every test-mode endpoint works at once.
- **One sandbox per project.** Save the response to `.env` (gitignored), never print or commit `apiKey` or
  `claimToken` (whoever has the token can take the store). Reuse it until `expiresAt` (7 days).
- Send a named `User-Agent`: some defaults (Python's) get a `403`.
- An unclaimed store sends **no buyer emails** (no receipts, no portal links), so tests mustn't wait for one.
- A human claims the store at creem.io/claim with the token (sign in, store name, category, country). The test
  key keeps working after the claim.
- This is also a pitch line: the agent provisions its own payments with no human in the loop.

## Basics
- Base URLs: `https://test-api.creem.io` (test) · `https://api.creem.io` (live). Header `x-api-key`.
- **Prices are integers in cents**; currencies are uppercase ISO codes (`EUR`, `USD`).
- Test cards (any future expiry, any CVC): `4111 1111 1111 1111` succeeds · `4507 9900 0000 0028` declined ·
  `…0010` insufficient funds · `…0044` wrong CVC.
- Errors: `429` carries `Retry-After`; `503` from the sandbox call means nothing was created.

## What we'll likely use
| Need | How |
|---|---|
| Products and tiers | `POST /v1/products` (one-time or recurring; trials, seats, discounts exist) |
| Take a payment | `POST /v1/checkouts` with `product_id` (+ `customer.email`, `metadata`, `success_url`) → returns a `checkout_url` to redirect to |
| Know it was paid | **Webhooks** (`checkout.completed`, `subscription.paid`, `subscription.canceled`, `subscription.expired`, `subscription.past_due`, `subscription.paused`, `subscription.scheduled_cancel`, `credits.granted`, refunds, disputes). Signed with **HMAC-SHA256** in the `creem-signature` header: verify it |
| Webhooks on a laptop | `creem listen --forward-to http://localhost:3000/api/webhooks` (the CLI registers a temporary endpoint and forwards with the real signature; no ngrok) |
| Prepaid balance / usage | **Customer Credits**: `POST /v1/customer-credits/accounts` for a customer, then credit and debit units, read the balance. Built for "buy a credit pack, each API call deducts". No tables to design, no race conditions |
| Metered billing | **Meters + usage events**: create a meter, ingest usage events, read consumed units (endpoints `create-meter`, `ingest-usage-events`, `get-meter-consumed-units`) |
| Sell software | **License keys** add-on: key format `ABCDE-FGHIJ-KLMNO-PQRST-UVWXY`, activation limits, expiry, validate/activate API |
| Self-service billing | Hosted **customer portal**; **storefronts** (hosted product pages); **short links** (l.creem.io with click and revenue attribution) |
| Revenue sharing | **Split payments** (programmable splits) and a built-in **affiliate program** |

## Agents
- **Hosted MCP:** `https://mcp.creem.io/mcp`, OAuth sign-in with a CREEM account (no key). Pick **Test mode** on
  the consent screen; **Live is preselected**. Tools: look up customers, subscriptions and payments; create
  products, checkout links and discount codes; cancel subscriptions.
  `claude mcp add --transport http creem https://mcp.creem.io/mcp` (already in this repo's `.mcp.json`).
- **CLI:** `npm install -g @creem_io/cli` (Node 22+), reads `CREEM_API_KEY`, infers test or live from it.
  `creem products list --json` · `creem checkouts create --data '{"productId":"prod_123","customer":{"email":"a@b.c"}}' --json` ·
  `creem credits entries acc_123 --all --output ndjson` · `creem login --api-key` with the sandbox key.
- **SDKs:** TypeScript core client (server-side only: the key stays on the backend), a Next.js adapter, a
  Better Auth plugin, a Convex component.
- **Sell to AI agents (Agentic Marketplace):** agents search listings, buy, and receive the goods: a license
  key, a file, **customer credits**, or a key our own system issues (`seller_access`, answered through the
  `marketplace.grant.requested` webhook). "Human pays": the agent hands its owner a checkout link; "agent pays"
  (rolling out): within limits its owner set. Self-serving agents can buy **one-time products only** (so sell a
  credit pack or a pass next to any subscription). **Listing is by invitation and needs a reviewed store**, so
  for today's demo it's a story to tell or a question for the CREEM team at their 10:30 workshop, not
  something to depend on.

## Gotchas
- Category check: the claim runs CREEM's usual review of what can be sold ("Account reviews" page). AI image and
  video products have their own integration guide.
- Live payments need a reviewed store with a website on its own domain: irrelevant today, everything runs in test mode.
