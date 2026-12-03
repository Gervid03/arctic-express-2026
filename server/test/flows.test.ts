import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { signPayload, verifySignature } from "../src/billing/creem";
import { processCreemEvent } from "../src/billing/webhooks";
import { setup } from "./helpers";

let t: Awaited<ReturnType<typeof setup>>;
beforeEach(async () => {
  t = await setup();
});
afterEach(async () => {
  await t.close();
});

async function human(email = "human@example.test") {
  const r = await t.api("POST", "/api/auth/login", { body: { email } });
  return r.body.api_key as string;
}

describe("agent onboarding and discovery", () => {
  it("serves discovery docs and pricing without auth", async () => {
    expect((await t.api("GET", "/SKILL.md")).body).toContain("POST http://test.local/api/agents/register");
    expect((await t.api("GET", "/llms.txt")).status).toBe(200);
    expect((await t.api("GET", "/openapi.json")).body.openapi).toBe("3.1.0");
    const pricing = (await t.api("GET", "/api/pricing")).body;
    expect(pricing.tiers.map((x: any) => x.tier)).toEqual(["scout", "hunter", "concierge"]);
  });

  it("lets an agent register, shop, and hit a structured 402", async () => {
    const reg = await t.api("POST", "/api/agents/register", { body: { name: "claude" } });
    expect(reg.status).toBe(201);
    const key = reg.body.api_key;

    const p = await t.api("POST", "/api/projects", { key, body: { title: "Winter jacket" } });
    expect(p.status).toBe(201);
    expect(p.body.tier).toBe("scout");

    const chat = await t.api("POST", `/api/projects/${p.body.id}/chat`, { key, body: { message: "warm winter jacket under 150, blue please" } });
    expect(chat.status).toBe(200);
    expect(chat.body.conditions.hard.max_price_cents).toBe(15000);
    expect(chat.body.candidates.length).toBeGreaterThan(0);
    expect(chat.body.candidates.every((c: any) => c.price_cents <= 15000)).toBe(true);
    expect(chat.body.candidates[0].provenance.source_url).toMatch(/^https:/);

    // Structured questions can be answered without a human.
    const answered = await t.api("POST", `/api/projects/${p.body.id}/chat`, { key, body: { answers: { warmth: "arctic" } } });
    expect(answered.body.conditions.hard.warmth).toBe("arctic");

    const cand = answered.body.candidates[0].id;
    const hist = await t.api("GET", `/api/candidates/${cand}/history`, { key });
    expect(hist.status).toBe(402);
    expect(hist.body.error.code).toBe("payment_required");
    expect(hist.body.error.required_tier).toBe("hunter");
    // Scout came from a free slot, so hunter costs its full wallet price.
    expect(hist.body.error.options[0]).toMatchObject({ method: "wallet", cost_credits: 20, mcp_tool: "purchase_tier" });

    // Free plan: 3 scout slots.
    for (const title of ["Laptop", "Boots"]) expect((await t.api("POST", "/api/projects", { key, body: { title } })).status).toBe(201);
    const fourth = await t.api("POST", "/api/projects", { key, body: { title: "Tent" } });
    expect(fourth.status).toBe(402);
    expect(fourth.body.error.code).toBe("slot_unavailable");
    expect(fourth.body.error.options.map((o: any) => o.method)).toEqual(["wallet", "subscription", "archive"]);

    // Archiving frees a slot.
    const all = (await t.api("GET", "/api/projects", { key })).body.projects;
    await t.api("PATCH", `/api/projects/${all[0].id}`, { key, body: { status: "archived" } });
    expect((await t.api("POST", "/api/projects", { key, body: { title: "Tent" } })).status).toBe(201);

    const activity = await t.api("GET", `/api/projects/${p.body.id}/activity`, { key });
    expect(activity.body.activity.some((a: any) => a.actor === "agent" && a.type === "project.created")).toBe(true);
  });

  it("lets a human claim an agent account and keeps its projects", async () => {
    const reg = (await t.api("POST", "/api/agents/register", { body: {} })).body;
    await t.api("POST", "/api/projects", { key: reg.api_key, body: { title: "Boots" } });
    const claim = await t.api("POST", "/api/claim", { body: { claim_token: reg.claim_token, email: "owner@example.test" } });
    expect(claim.status).toBe(200);
    const list = await t.api("GET", "/api/projects", { key: claim.body.api_key });
    expect(list.body.projects.map((p: any) => p.title)).toEqual(["Boots"]);
    expect((await t.api("POST", "/api/claim", { body: { claim_token: reg.claim_token, email: "x@example.test" } })).status).toBe(404);
  });
});

describe("wallet: agents pay per project", () => {
  it("tops up via CREEM checkout, then the agent unlocks a tier within its limit", async () => {
    const hkey = await human();
    const agentKey = (await t.api("POST", "/api/api-keys", { key: hkey, body: { actor: "agent", label: "claude" } })).body.api_key;
    const p = (await t.api("POST", "/api/projects", { key: agentKey, body: { title: "Jacket" } })).body;

    const empty = await t.api("POST", `/api/projects/${p.id}/purchase`, { key: agentKey, body: { tier: "hunter" } });
    expect(empty.status).toBe(402);
    expect(empty.body.error.code).toBe("wallet_empty");

    // Agent fetches a link for its human; human pays.
    const link = await t.api("POST", "/api/billing/checkout", { key: agentKey, body: { product: "wallet_credits_100", credits: 200 } });
    expect(link.status).toBe(201);
    expect(link.body.amount_cents).toBe(2000);
    expect(link.body.checkout_url).toContain("/dev/checkout/");
    await t.pay(link.body.checkout_id);
    expect((await t.api("GET", "/api/wallet", { key: agentKey })).body.balance_credits).toBe(200);

    const buy = await t.api("POST", `/api/projects/${p.id}/purchase`, { key: agentKey, body: { tier: "hunter" } });
    expect(buy.status).toBe(200);
    expect(buy.body.charged_credits).toBe(20);
    expect(buy.body.project.tier).toBe("hunter");

    // Idempotent: repeating does not charge again.
    const again = await t.api("POST", `/api/projects/${p.id}/purchase`, { key: agentKey, body: { tier: "hunter" } });
    expect(again.body.charged_credits).toBe(0);
    expect((await t.api("GET", "/api/wallet", { key: agentKey })).body.balance_credits).toBe(180);

    // Now history works.
    await t.api("POST", `/api/projects/${p.id}/chat`, { key: agentKey, body: { message: "warm jacket under 200" } });
    const cands = (await t.api("GET", `/api/projects/${p.id}/candidates`, { key: agentKey })).body.candidates;
    const hist = await t.api("GET", `/api/candidates/${cands[0].id}/history`, { key: agentKey });
    expect(hist.status).toBe(200);
    expect(hist.body.snapshots.length).toBeGreaterThan(5);
    expect(["good_time_to_buy", "average", "wait"]).toContain(hist.body.summary.verdict);

    // Upgrade to concierge costs only the difference (50 - 20 = 30), but the limit is 40 per project.
    const lim = await t.api("PATCH", "/api/wallet", { key: hkey, body: { agent_spend_limit_per_project: 40 } });
    expect(lim.status).toBe(200);
    const over = await t.api("POST", `/api/projects/${p.id}/purchase`, { key: agentKey, body: { tier: "concierge" } });
    expect(over.status).toBe(402);
    expect(over.body.error).toMatchObject({ code: "budget_exceeded", cost_credits: 30, spent_on_project: 20, limit: 40 });

    // A 90-day pass costs 2.5x; extending the active hunter pass needs extend: true.
    await t.api("PATCH", "/api/wallet", { key: hkey, body: { agent_spend_limit_per_project: 200 } });
    const before = new Date((await t.api("GET", `/api/projects/${p.id}`, { key: agentKey })).body.pass.until).getTime();
    const ext = await t.api("POST", `/api/projects/${p.id}/purchase`, { key: agentKey, body: { tier: "hunter", term_days: 90, extend: true } });
    expect(ext.body).toMatchObject({ charged_credits: 40, extended: true, term_days: 90 });
    expect(new Date(ext.body.active_until).getTime() - before).toBe(90 * 24 * 3600 * 1000);
    expect((await t.api("GET", "/api/wallet", { key: agentKey })).body.balance_credits).toBe(140);

    // When the pass runs out, the project falls back to its slot tier (scout).
    const { projects } = await import("../src/db/schema");
    await t.ctx.db.update(projects).set({ purchasedUntil: new Date(Date.now() - 1000) });
    const expired = (await t.api("GET", `/api/projects/${p.id}`, { key: agentKey })).body;
    expect(expired).toMatchObject({ tier: "scout", pass: { tier: "hunter", active: false } });

    // Agents cannot raise their own limit.
    const sneaky = await t.api("PATCH", "/api/wallet", { key: agentKey, body: { agent_spend_limit_per_project: 9999 } });
    expect(sneaky.status).toBe(403);
    expect(sneaky.body.error.code).toBe("human_required");
  });
});

describe("project passes by card", () => {
  it("sells a 30 or 90 day pass for one project, and wallet credits in multiples of 100", async () => {
    const key = await human();
    const p = (await t.api("POST", "/api/projects", { key, body: { title: "Tent" } })).body;
    const co = await t.api("POST", `/api/projects/${p.id}/checkout`, { key, body: { tier: "concierge", term_days: 90 } });
    expect(co.status).toBe(201);
    expect(co.body).toMatchObject({ product: "project_concierge_90d", amount_cents: 1000 });
    await t.pay(co.body.checkout_id);
    const after = (await t.api("GET", `/api/projects/${p.id}`, { key })).body;
    expect(after).toMatchObject({ tier: "concierge", tier_source: "pass", pass: { tier: "concierge", active: true } });
    const days = (new Date(after.pass.until).getTime() - Date.now()) / 86400000;
    expect(days).toBeGreaterThan(89.9);
    expect((await t.api("POST", `/api/projects/${p.id}/checkout`, { key, body: { tier: "hunter" } })).status).toBe(409);
    expect((await t.api("POST", `/api/projects/${p.id}/checkout`, { key, body: { tier: "hunter", term_days: 60 } })).status).toBe(400);

    expect((await t.api("POST", "/api/billing/checkout", { key, body: { product: "wallet_credits_100", credits: 150 } })).status).toBe(400);
    const w = await t.api("POST", "/api/billing/checkout", { key, body: { product: "wallet_credits_100", credits: 500 } });
    expect(w.body.amount_cents).toBe(5000);
    await t.pay(w.body.checkout_id);
    expect((await t.api("GET", "/api/wallet", { key })).body.balance_credits).toBe(500);

    const pricing = (await t.api("GET", "/api/pricing")).body;
    expect(pricing.plans[0].name).toBe("Basic");
    expect(pricing.tiers[1].passes).toEqual([
      { term_days: 30, credits: 20, price_cents: 200, product: "project_hunter_30d" },
      { term_days: 90, credits: 40, price_cents: 400, product: "project_hunter_90d" },
    ]);
    expect(pricing.plans.map((x: any) => x.price_cents_per_month)).toEqual([0, 299, 799]);

    // Scout passes are too small for a card payment (CREEM's fixed fee): wallet only.
    const scout = await t.api("POST", `/api/projects/${p.id}/checkout`, { key, body: { tier: "scout" } });
    expect(scout.status).toBe(400);
    expect(scout.body.error).toMatchObject({ code: "use_wallet", cost_credits: 5 });
  });
});

describe("subscriptions: plans give slots", () => {
  it("activates a plan, hands out slots, upgrades, and demotes projects when it ends", async () => {
    const key = await human();
    const co = await t.api("POST", "/api/billing/checkout", { key, body: { product: "plan_plus_monthly" } });
    expect(co.status).toBe(201);
    // First subscription: Plus starts with a 7-day free trial.
    expect(co.body).toMatchObject({ trial_days: 7, due_today_cents: 0 });
    expect(t.fake.checkouts.get(co.body.checkout_id)!.trialPeriodDays).toBe(7);
    const events = await t.pay(co.body.checkout_id);
    expect(events.map((e) => e.eventType)).toEqual(["checkout.completed", "subscription.trialing"]);

    const me = (await t.api("GET", "/api/me", { key })).body;
    expect(me.account).toMatchObject({ plan: "plus", plan_status: "trialing" });
    expect(me.slots.free).toEqual({ scout: null, hunter: 3, concierge: 0 });

    // Scout by default; hunter uses a hunter slot.
    const scout = (await t.api("POST", "/api/projects", { key, body: { title: "Socks" } })).body;
    expect(scout).toMatchObject({ tier: "scout", tier_source: "slot" });
    const hunters = [];
    for (const title of ["Jacket", "Boots", "Gloves"]) {
      const r = await t.api("POST", "/api/projects", { key, body: { title, tier: "hunter" } });
      expect(r.body).toMatchObject({ tier: "hunter", tier_source: "slot" });
      hunters.push(r.body);
    }
    const noSlot = await t.api("POST", "/api/projects", { key, body: { title: "Hat", tier: "hunter" } });
    expect(noSlot.status).toBe(402);
    expect(noSlot.body.error).toMatchObject({ code: "slot_unavailable", tier: "hunter" });
    expect(noSlot.body.error.options[1].call.body.product).toBe("plan_plus_monthly");

    // Concierge needs Pro.
    const conc = await t.api("POST", `/api/projects/${scout.id}/slot`, { key, body: { tier: "concierge" } });
    expect(conc.status).toBe(402);

    expect((await t.api("POST", "/api/billing/checkout", { key, body: { product: "plan_pro_monthly" } })).body.error.code).toBe("already_subscribed");
    const up = await t.api("POST", "/api/billing/plan/change", { key, body: { plan: "pro" } });
    expect(up.status).toBe(200);
    // 7 hunter slots left, plus 3 concierge slots that can also host hunters.
    expect((await t.api("GET", "/api/me", { key })).body.slots.free).toEqual({ scout: null, hunter: 10, concierge: 3 });
    expect((await t.api("POST", `/api/projects/${scout.id}/slot`, { key, body: { tier: "concierge" } })).body.tier).toBe("concierge");

    // Subscription ends → Free (3 scout). Oldest projects keep scout slots, the newest loses its slot.
    const account = await t.ctx.db.query.accounts.findFirst();
    await processCreemEvent(t.ctx, t.fake.expireSubscription(account!.creemSubscriptionId!) as any);
    const after = (await t.api("GET", "/api/projects", { key })).body.projects;
    const byTitle = Object.fromEntries(after.map((p: any) => [p.title, p.slot_tier]));
    expect(byTitle).toEqual({ Socks: "scout", Jacket: "scout", Boots: "scout", Gloves: null });
    const notes = (await t.api("GET", "/api/notifications", { key })).body.notifications;
    expect(notes.filter((n: any) => n.type === "slot_downgraded")).toHaveLength(4);

    // Coming back later: no second trial.
    const again = await t.api("POST", "/api/billing/checkout", { key, body: { product: "plan_plus_monthly" } });
    expect(again.body.trial_days).toBeUndefined();
    expect(t.fake.checkouts.get(again.body.checkout_id)!.trialPeriodDays).toBe(0);
  });

  it("links humans to CREEM's customer portal", async () => {
    const key = await human();
    expect((await t.api("POST", "/api/billing/portal", { key })).body.error.code).toBe("no_customer");
    await t.pay((await t.api("POST", "/api/billing/checkout", { key, body: { product: "wallet_credits_100" } })).body.checkout_id);
    const portal = await t.api("POST", "/api/billing/portal", { key });
    expect(portal.status).toBe(200);
    expect(portal.body.portal_url).toMatch(/^http:\/\/test\.local\/dev\/portal\/cust_fake_/);

    const agent = (await t.api("POST", "/api/api-keys", { key, body: { actor: "agent", label: "bot" } })).body.api_key;
    expect((await t.api("POST", "/api/billing/portal", { key: agent })).status).toBe(403);
  });
});

describe("sellers: sponsored offers paid with credits", () => {
  it("charges a seller once per project and never shows ads to concierge", async () => {
    const skey = await human("shop@example.test");
    await t.api("POST", "/api/sellers", { key: skey, body: { name: "Fjell Outlet" } });
    const co = await t.api("POST", "/api/sellers/me/checkout", { key: skey, body: {} });
    await t.pay(co.body.checkout_id, "shop@example.test");
    expect((await t.api("GET", "/api/sellers/me", { key: skey })).body.balance_credits).toBe(100);
    await t.api("POST", "/api/sellers/me/offers", {
      key: skey,
      body: {
        title: "Fjell Parka −20%",
        url: "https://fjell.example/parka",
        price_cents: 11900,
        category: "jacket",
        keywords: ["jacket", "parka"],
        attributes: { warmth: "arctic", color: "blue", waterproof: true, ships_to: ["FI", "SE"] },
      },
    });

    const key = await human();
    const p = (await t.api("POST", "/api/projects", { key, body: { title: "Winter jacket" } })).body;
    await t.api("POST", `/api/projects/${p.id}/chat`, { key, body: { message: "warm jacket under 150" } });
    for (let i = 0; i < 3; i++) {
      const list = (await t.api("GET", `/api/projects/${p.id}/candidates`, { key })).body;
      expect(list.sponsored).toHaveLength(1);
      expect(list.sponsored[0]).toMatchObject({ sponsored: true, label: "Sponsored", sponsor: "Fjell Outlet" });
      expect(list.sponsored[0].match_score).toBeGreaterThan(0.5);
      expect(list.sponsored[0].matched).toEqual(expect.arrayContaining(["max_price_cents", "warmth"]));
      expect(list.sponsored[0].reason).toContain("Matches");
      expect(list.candidates.every((c: any) => c.sponsored === false)).toBe(true);
    }
    expect((await t.api("GET", "/api/sellers/me", { key: skey })).body.balance_credits).toBe(99);

    // The shopper's agent can opt this project out of paid placements.
    await t.api("PATCH", `/api/projects/${p.id}`, {
      key,
      body: { conditions: { ad_preferences: { enabled: false } } },
    });
    const afterOptOutChat = (await t.api("POST", `/api/projects/${p.id}/chat`, { key, body: { message: "blue if possible" } })).body;
    expect(afterOptOutChat.conditions.ad_preferences).toEqual({ enabled: false });
    expect(afterOptOutChat.sponsored).toHaveLength(0);
    expect((await t.api("GET", `/api/projects/${p.id}/candidates`, { key })).body.sponsored).toHaveLength(0);
    expect((await t.api("GET", "/api/sellers/me", { key: skey })).body.balance_credits).toBe(99);

    // An offer above the shopper's budget is not shown (and not charged).
    const ckey = await human("cheap@example.test");
    const cheap = (await t.api("POST", "/api/projects", { key: ckey, body: { title: "jacket" } })).body;
    await t.api("POST", `/api/projects/${cheap.id}/chat`, { key: ckey, body: { message: "jacket under 100" } });
    expect((await t.api("GET", `/api/projects/${cheap.id}/candidates`, { key: ckey })).body.sponsored).toHaveLength(0);

    // Concierge projects never see sponsored offers.
    const vkey = await human("vip@example.test");
    await t.pay((await t.api("POST", "/api/billing/checkout", { key: vkey, body: { product: "plan_pro_monthly" } })).body.checkout_id, "vip@example.test");
    const vip = (await t.api("POST", "/api/projects", { key: vkey, body: { title: "Winter jacket", tier: "concierge" } })).body;
    expect(vip.tier).toBe("concierge");
    expect((await t.api("GET", `/api/projects/${vip.id}/candidates`, { key: vkey })).body.sponsored).toHaveLength(0);
    expect((await t.api("GET", "/api/sellers/me", { key: skey })).body.balance_credits).toBe(99);

    // The ads dashboard.
    const dash = (await t.api("GET", "/api/sellers/me/dashboard", { key: skey })).body;
    expect(dash.seller.balance_credits).toBe(99);
    expect(dash.totals).toMatchObject({ deliveries: 1, credits_spent: 1, active_offers: 1 });
    expect(dash.offers[0]).toMatchObject({ deliveries: 1, credits_spent: 1 });
    expect(dash.offers[0].last_delivery_at).toBeTruthy();
    // Reach honors the shopper's opt-out; the other projects are over budget or concierge.
    expect(dash.offers[0].matching_projects_now).toBe(0);
    expect(dash.by_category).toEqual([{ category: "jacket", offers: 1, deliveries: 1 }]);
    expect(dash.ledger_source).toBe("creem");
    expect(dash.ledger.map((e: any) => [e.side, e.amount])).toEqual([["debit", 1], ["credit", 100]]);
  });
});

describe("short links to checkouts", () => {
  it("hands out a short link that redirects, counts clicks, and closes once paid", async () => {
    const key = await human();
    const agent = (await t.api("POST", "/api/api-keys", { key, body: { actor: "agent", label: "bot" } })).body.api_key;
    const co = (await t.api("POST", "/api/billing/checkout", { key: agent, body: { product: "wallet_credits_100" } })).body;
    expect(co.short_url).toMatch(/^http:\/\/test\.local\/c\/[2-9a-z]{7}$/);
    expect(co.short_url.length).toBeLessThan(co.checkout_url.length + 10);
    const path = new URL(co.short_url).pathname;

    const r = await t.app.request(path);
    expect(r.status).toBe(302);
    expect(r.headers.get("location")).toBe(co.checkout_url);
    await t.app.request(path.toUpperCase().replace("/C/", "/c/")); // codes are case-insensitive

    const pay = (await t.api("GET", `/api/billing/payments/${co.payment_id}`, { key })).body;
    expect(pay.link).toMatchObject({ short_url: co.short_url, clicks: 2, created_by: "agent" });

    await t.pay(co.checkout_id);
    const after = await t.app.request(path);
    expect(after.status).toBe(200);
    expect(await after.text()).toContain("Already paid");

    expect((await t.app.request("/c/zzzzzzz")).status).toBe(404);
  });

  it("expires links", async () => {
    const key = await human();
    const co = (await t.api("POST", "/api/billing/checkout", { key, body: { product: "wallet_credits_100" } })).body;
    const { shortLinks } = await import("../src/db/schema");
    await t.ctx.db.update(shortLinks).set({ expiresAt: new Date(Date.now() - 1000) });
    expect((await t.app.request(new URL(co.short_url).pathname)).status).toBe(410);
  });
});

describe("tracking and callbacks", () => {
  it("detects a price drop on recheck and notifies", async () => {
    const key = await human();
    await t.pay((await t.api("POST", "/api/billing/checkout", { key, body: { product: "plan_plus_monthly" } })).body.checkout_id);
    const p = (await t.api("POST", "/api/projects", { key, body: { title: "Jacket", tier: "hunter" } })).body;
    const chat = (await t.api("POST", `/api/projects/${p.id}/chat`, { key, body: { message: "warm jacket under 200" } })).body;
    const cand = chat.candidates[0];

    const tr = await t.api("POST", `/api/candidates/${cand.id}/track`, { key, body: { target_price_cents: cand.price_cents - 500 } });
    expect(tr.status).toBe(201);
    expect(tr.body.every_hours).toBe(24);

    t.tracker.forceDropPercent = 10;
    const re = await t.api("POST", `/api/projects/${p.id}/recheck`, { key });
    expect(re.body.checked).toBe(1);
    expect(re.body.changes[0]).toMatchObject({ candidate_id: cand.id, type: "target_reached", drop_percent: 10 });

    const n = await t.api("GET", "/api/notifications?unread=true", { key });
    expect(n.body.notifications).toHaveLength(1);
  });

  it("requires hunter for tracking on the free plan", async () => {
    const key = await human();
    const p = (await t.api("POST", "/api/projects", { key, body: { title: "Jacket" } })).body;
    const chat = (await t.api("POST", `/api/projects/${p.id}/chat`, { key, body: { message: "warm jacket under 200" } })).body;
    const tr = await t.api("POST", `/api/candidates/${chat.candidates[0].id}/track`, { key, body: {} });
    expect(tr.status).toBe(402);
    expect(tr.body.error.required_tier).toBe("hunter");
  });
});

describe("CREEM webhooks", () => {
  it("verifies signatures and ignores duplicates", async () => {
    const raw = JSON.stringify({ id: "evt_1", eventType: "refund.created", object: {} });
    expect(verifySignature(raw, signPayload(raw, "whsec_x"), "whsec_x")).toBe(true);
    expect(verifySignature(raw, signPayload(raw, "other"), "whsec_x")).toBe(false);

    const first = await t.api("POST", "/api/webhooks/creem", { body: JSON.parse(raw) });
    const second = await t.api("POST", "/api/webhooks/creem", { body: JSON.parse(raw) });
    expect(first.body.result).toBe("ignored");
    expect(second.body.result).toBe("duplicate");
  });
});

describe("MCP", () => {
  it("lists tools and returns payment_required as structured content", async () => {
    const reg = (await t.api("POST", "/api/agents/register", { body: {} })).body;
    const rpc = (id: number, method: string, params: unknown) =>
      t.app.request("/mcp", {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json, text/event-stream", authorization: `Bearer ${reg.api_key}` },
        body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
      });
    const init = await rpc(1, "initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "test", version: "1" } });
    expect(init.status).toBe(200);

    const tools = await (await rpc(2, "tools/list", {})).json();
    const names = tools.result.tools.map((x: any) => x.name);
    expect(names).toEqual(expect.arrayContaining(["register_agent", "create_project", "chat", "purchase_tier", "get_checkout_link", "track_candidate"]));

    const created = await (await rpc(3, "tools/call", { name: "create_project", arguments: { title: "Jacket" } })).json();
    const projectId = created.result.structuredContent.id;
    await rpc(4, "tools/call", { name: "chat", arguments: { project_id: projectId, message: "jacket under 150" } });
    const cands = await (await rpc(5, "tools/call", { name: "get_candidates", arguments: { project_id: projectId } })).json();
    const candId = cands.result.structuredContent.candidates[0].id;
    const hist = await (await rpc(6, "tools/call", { name: "get_price_history", arguments: { candidate_id: candId } })).json();
    expect(hist.result.isError).toBe(false);
    expect(hist.result.structuredContent).toMatchObject({ status: "payment_required", required_tier: "hunter" });
  });
});
