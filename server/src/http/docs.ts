/** Agent-facing discovery documents: /llms.txt, /SKILL.md, /openapi.json */

export const llmsTxt = (base: string) => `# Arctic Express

> Shopping research API for humans and AI agents. Describe what you want to buy; get ranked candidates
> with sourced prices, price history (Time Machine), tracking and price-drop alerts. Payments via CREEM.

Agents can onboard without a human: POST ${base}/api/agents/register returns an API key.

## Docs
- [SKILL.md](${base}/SKILL.md): step-by-step guide for agents
- [OpenAPI](${base}/openapi.json): REST reference
- [Pricing](${base}/api/pricing): machine-readable tiers and entitlements
- [MCP](${base}/mcp): Streamable HTTP MCP server (same features as REST)
`;

export const skillMd = (base: string) => `---
name: arctic-express
description: Research products to buy, compare candidates with sourced prices, check price history and track price drops. Use when a user wants to buy something and needs options, comparisons or the right moment to buy.
---

# Arctic Express for agents

Base URL: ${base}
Auth: \`Authorization: Bearer <api_key>\` (REST and MCP). MCP endpoint: ${base}/mcp

## 1. Get a key (no signup)
\`\`\`bash
curl -X POST ${base}/api/agents/register -H 'content-type: application/json' -d '{"name":"my-agent"}'
\`\`\`
Returns \`api_key\` and \`claim_url\`. Give \`claim_url\` to your human: they claim the account, fund the wallet and set your spend limit.

## 2. Create a project and chat
\`\`\`bash
curl -X POST ${base}/api/projects -H "authorization: Bearer $KEY" -H 'content-type: application/json' \\
  -d '{"title":"Winter jacket","request":"warm winter jacket under 150 EUR, blue if possible"}'
curl -X POST ${base}/api/projects/$PROJECT/chat -H "authorization: Bearer $KEY" -H 'content-type: application/json' \\
  -d '{"message":"warm winter jacket under 150 EUR, blue if possible"}'
\`\`\`
The response has \`reply\`, \`questions\` (structured; answer with \`{"answers":{"<id>":<value>}}\` when you already know), \`conditions\`, \`candidates\` and \`sponsored\` (paid placements, always labeled, never mixed into the ranking).

You can also skip chat and set conditions directly: \`PATCH /api/projects/{id}\` with \`{"conditions":{"hard":{"max_price_cents":15000},"soft":{"color":"blue"}}}\`.

## 3. Tiers and slots
Each project has a tier: scout < hunter < concierge. See \`GET /api/pricing\`.
- scout: candidates and chat
- hunter: + price history (90 days), tracking, callbacks
- concierge: + 1-year history, tracking twice a day, no sponsored offers

Your human's plan gives **slots**: how many projects of each tier can be open at once.
- Basic (free): 3 scout. Plus (€2.99/mo): unlimited scout + 3 hunter. Pro (€7.99/mo): unlimited scout + 10 hunter + 3 concierge.
- A higher slot can host a lower tier. Archiving a project frees its slot.
- See free slots with \`GET /api/me\` (MCP: get_account).

Or buy a **project pass**: one tier for one project for 30 or 90 days (90 days = 2× the price), with wallet
credits or by card. After the term the project falls back to its slot tier.

Effective tier = max(slot tier, active pass tier).

## 4. When you get HTTP 402
Body: \`{"error":{"code":"payment_required" | "slot_unavailable","required_tier":"hunter","options":[...]}}\`
1. Free slot? \`POST /api/projects/{id}/slot {"tier":"hunter"}\` (MCP: assign_slot). Free of charge.
2. Wallet funded? \`POST /api/projects/{id}/purchase {"tier":"hunter","term_days":30}\` (MCP: purchase_tier). 30 days: scout 5 credits, hunter 20, concierge 50 (90 days: 10 / 40 / 100); upgrades charge the difference; add \`"extend":true\` to extend an active pass of the same tier (a plain repeat is free). No human needed, limited by the human's per-project spend limit.
3. \`wallet_empty\` / \`insufficient_credits\`: get a link with \`POST /api/billing/checkout {"product":"wallet_credits_100","credits":200}\` (MCP: get_checkout_link) and give \`short_url\` (a short link to the same checkout) to your human. Retry after they pay. Or a card link for just this project: \`POST /api/projects/{id}/checkout {"tier":"hunter","term_days":30}\` (MCP: get_project_checkout_link).
4. \`budget_exceeded\`: ask your human to raise the limit.

To open a project that is paid with credits from the start: \`POST /api/projects {"title":"...","tier":"hunter","pay_with":"wallet"}\`.

Purchases are idempotent per project state (a retry never charges twice). You may also send an \`Idempotency-Key\` header.

## 5. Track prices
\`\`\`bash
curl -X POST ${base}/api/candidates/$CANDIDATE/track -H "authorization: Bearer $KEY" -H 'content-type: application/json' \\
  -d '{"target_price_cents":12000,"callback_url":"https://your-agent.example/hooks"}'
\`\`\`
Callbacks are POSTed as \`{"event":"price.price_drop"|"price.target_reached","data":{...}}\` with header \`X-AE-Signature\` = hex HMAC-SHA256 of the body using the \`callback_secret\` returned once at creation.

## Errors
Always \`{"error":{"code":"...","message":"..."}}\`. Codes: unauthorized, not_found, invalid_request, payment_required, slot_unavailable, wallet_empty, insufficient_credits, budget_exceeded, human_required, already_subscribed.

Every price carries provenance (\`source_url\`, \`captured_at\`).
`;

export function openApiDocument(base: string) {
  const op = (summary: string, extra: Record<string, unknown> = {}) => ({ summary, responses: { "200": { description: "OK" } }, ...extra });
  const authed = { security: [{ bearer: [] }] };
  const json = (props: Record<string, unknown>, required: string[] = []) => ({
    requestBody: { content: { "application/json": { schema: { type: "object", properties: props, required } } } },
  });
  return {
    openapi: "3.1.0",
    info: { title: "Arctic Express API", version: "0.1.0", description: "Shopping research for humans and agents. See /SKILL.md." },
    servers: [{ url: base }],
    components: { securitySchemes: { bearer: { type: "http", scheme: "bearer" } } },
    paths: {
      "/api/pricing": { get: op("Tiers, plans and entitlements") },
      "/api/agents/register": { post: op("Register an agent and get an API key", json({ name: { type: "string" } })) },
      "/api/auth/login": { post: op("Demo sign-in by email (humans)", json({ email: { type: "string" } }, ["email"])) },
      "/api/claim": { post: op("Claim an agent account", json({ claim_token: { type: "string" }, email: { type: "string" } }, ["claim_token", "email"])) },
      "/api/me": { get: op("Current account", authed) },
      "/api/api-keys": { post: op("Issue an API key (humans)", { ...authed, ...json({ label: { type: "string" }, actor: { enum: ["human", "agent"] } }) }) },
      "/api/projects": {
        get: op("List projects", authed),
        post: op("Create a project", {
          ...authed,
          ...json({
            title: { type: "string" },
            request: { type: "string" },
            category: { type: "string" },
            tier: { enum: ["scout", "hunter", "concierge"] },
            pay_with: { enum: ["slot", "wallet"] },
            conditions: { type: "object" },
          }),
        }),
      },
      "/api/projects/{id}/slot": { post: op("Use a plan slot for this project (tier null releases it)", { ...authed, ...json({ tier: { enum: ["scout", "hunter", "concierge", null] } }) }) },
      "/api/projects/{id}": { get: op("Get a project", authed), patch: op("Update title, status or conditions", authed) },
      "/api/projects/{id}/chat": { post: op("Chat with the shopping agent", { ...authed, ...json({ message: { type: "string" }, answers: { type: "object" } }) }) },
      "/api/projects/{id}/messages": { get: op("Chat history", authed) },
      "/api/projects/{id}/candidates": { get: op("Ranked candidates and sponsored offers", authed) },
      "/api/projects/{id}/purchase": {
        post: op("Buy a project pass with wallet credits", { ...authed, ...json({ tier: { enum: ["scout", "hunter", "concierge"] }, term_days: { enum: [30, 90] } }, ["tier"]) }),
      },
      "/api/projects/{id}/checkout": {
        post: op("Card checkout for a project pass", { ...authed, ...json({ tier: { enum: ["scout", "hunter", "concierge"] }, term_days: { enum: [30, 90] } }, ["tier"]) }),
      },
      "/api/projects/{id}/recheck": { post: op("Re-check tracked prices now", authed) },
      "/api/projects/{id}/activity": { get: op("Activity log (human and agent actions)", authed) },
      "/api/candidates/{id}": { patch: op("Reject or restore a candidate", { ...authed, ...json({ status: { enum: ["active", "rejected"] } }) }) },
      "/api/candidates/{id}/history": { get: op("Price history with verdict", authed) },
      "/api/candidates/{id}/track": {
        post: op("Start tracking", { ...authed, ...json({ target_price_cents: { type: "integer" }, callback_url: { type: "string" } }) }),
        delete: op("Stop tracking", authed),
      },
      "/api/notifications": { get: op("Notifications", authed) },
      "/api/wallet": { get: op("Wallet balance and agent spend limit", authed), patch: op("Set agent spend limit (humans)", authed) },
      "/api/billing/checkout": {
        post: op("CREEM checkout for a plan or wallet top-up", {
          ...authed,
          ...json({ product: { enum: ["plan_plus_monthly", "plan_pro_monthly", "wallet_credits_100"] }, credits: { type: "integer", multipleOf: 100 } }, ["product"]),
        }),
      },
      "/api/billing/plan/change": { post: op("Change plan between plus and pro (prorated)", { ...authed, ...json({ plan: { enum: ["plus", "pro"] } }, ["plan"]) }) },
      "/api/billing/payments/{id}": { get: op("Payment status (+ short link clicks)", authed) },
      "/c/{code}": { get: op("Short link: redirects to the CREEM checkout (410 when expired)") },
      "/api/billing/payments/{id}/sync": { post: op("Pull checkout status from CREEM and fulfil if paid", authed) },
      "/api/billing/plan/cancel": { post: op("Cancel plan at period end", authed) },
      "/api/billing/portal": { post: op("Link to CREEM's customer portal (invoices, payment method, cancel)", authed) },
      "/api/sellers": { post: op("Become a seller", authed) },
      "/api/sellers/me": { get: op("Seller profile and credit balance", authed) },
      "/api/sellers/me/checkout": { post: op("Buy sponsored-offer credits", authed) },
      "/api/sellers/me/dashboard": { get: op("Ads dashboard: balance, deliveries, reach, demand, CREEM ledger", authed) },
      "/api/sellers/me/offers": { get: op("List offers", authed), post: op("Create an offer", authed) },
      "/api/sellers/demand": { get: op("Anonymized demand by category", authed) },
      "/api/webhooks/creem": { post: op("CREEM webhook receiver") },
    },
  };
}

export const devCheckoutPage = (id: string, productId: string, status: string) => `<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Test checkout</title>
<style>body{font-family:system-ui;max-width:420px;margin:48px auto;padding:0 16px}button{padding:10px 16px;font-size:16px}</style></head>
<body><h1>Test checkout</h1>
<p>Simulated CREEM checkout (CREEM_MODE=fake). No money moves.</p>
<p>Product: <code>${productId}</code><br>Checkout: <code>${id}</code><br>Status: <b>${status}</b></p>
${status === "pending" ? `<form method="post" action="/dev/checkout/${id}/complete"><label>Email <input name="email" value="buyer@example.test"></label><br><br><button>Pay (test)</button></form>` : "<p>Already paid.</p>"}
</body></html>`;
