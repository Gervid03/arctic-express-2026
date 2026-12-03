import { and, desc, eq } from "drizzle-orm";
import { Hono } from "hono";
import { cors } from "hono/cors";
import { FakeCreemGateway, verifySignature } from "../billing/creem";
import { processCreemEvent, type CreemEvent } from "../billing/webhooks";
import { activities } from "../db/schema";
import { isPassTerm, PLANS, pricingDocument, type Plan, type Tier } from "../domain/entitlements";
import { ApiError, badRequest } from "../domain/errors";
import { mountMcp } from "../mcp/server";
import { accountView, authenticate, claimAccount, demoLogin, issueApiKey, registerAgent, requireHuman } from "../services/accounts";
import { cancelPlan, changePlan, createAccountCheckout, createPortalLink, createProjectCheckout, createSellerCheckout, getPayment, setAgentSpendLimit, syncPayment } from "../services/billing";
import type { Caller, Ctx } from "../services/context";
import {
  assignSlot,
  chat,
  createProject,
  slotSummary,
  effectiveTier,
  listCandidates,
  listMessages,
  listProjects,
  loadProject,
  priceHistory,
  projectView,
  setCandidateStatus,
  updateProject,
} from "../services/projects";
import { linkStats, resolveShortLink } from "../services/links";
import { checkShopper } from "../services/shopper";
import { sponsoredForExternal } from "../services/ads-bridge";
import { createOffer, createSeller, demandSummary, listOffers, mySeller, sellerDashboard, sellerView, updateOffer } from "../services/sellers";
import { listNotifications, markNotificationRead, recheckProject, startTracking, stopTracking } from "../services/tracking";
import { purchaseTier, walletView } from "../services/wallet";
import { devCheckoutPage, llmsTxt, openApiDocument, skillMd } from "./docs";

type Env = { Variables: { caller: Caller } };

async function body<T = Record<string, any>>(c: { req: { json: () => Promise<unknown> } }): Promise<T> {
  try {
    return ((await c.req.json()) ?? {}) as T;
  } catch {
    return {} as T;
  }
}

export function createHttpApp(ctx: Ctx) {
  const app = new Hono<Env>();

  app.use("*", cors({ origin: "*", allowHeaders: ["Authorization", "Content-Type", "Idempotency-Key", "Mcp-Session-Id"], exposeHeaders: ["Mcp-Session-Id"] }));

  app.onError((err, c) => {
    if (err instanceof ApiError) return c.json(err.toJSON(), err.status);
    console.error(err);
    return c.json({ error: { code: "internal_error", message: "Something went wrong on our side. Safe to retry." } }, 500);
  });
  app.notFound((c) => c.json({ error: { code: "not_found", message: `No route for ${c.req.method} ${c.req.path}`, docs: "/openapi.json" } }, 404));

  // ---------------------------------------------------------------- discovery
  app.get("/", (c) =>
    c.json({
      name: "Arctic Express",
      description: "Shopping research for humans and their agents: candidates, price history, tracking and alerts.",
      for_agents: { skill: "/SKILL.md", llms_txt: "/llms.txt", openapi: "/openapi.json", mcp: "/mcp", register: "POST /api/agents/register", pricing: "/api/pricing" },
    }),
  );
  app.get("/llms.txt", (c) => c.text(llmsTxt(ctx.config.publicUrl)));
  app.get("/SKILL.md", (c) => c.body(skillMd(ctx.config.publicUrl), 200, { "content-type": "text/markdown; charset=utf-8" }));
  app.get("/openapi.json", (c) => c.json(openApiDocument(ctx.config.publicUrl)));
  app.get("/api/pricing", (c) => c.json(pricingDocument()));
  app.get("/healthz", (c) => c.json({ ok: true, creem: ctx.creem.mode }));

  // ---------------------------------------------------------------- onboarding
  app.post("/api/agents/register", async (c) => c.json(await registerAgent(ctx, await body(c)), 201));
  app.post("/api/auth/login", async (c) => c.json(await demoLogin(ctx, await body(c))));
  app.post("/api/claim", async (c) => c.json(await claimAccount(ctx, await body(c))));

  // ---------------------------------------------------------------- webhooks
  // Service-to-service: sponsored offers for a project of the Python research backend (backend/).
  app.post("/internal/ads/match", async (c) => {
    const key = process.env.ADS_INTERNAL_KEY;
    if (!key || c.req.header("x-internal-key") !== key) return c.json({ error: { code: "forbidden", message: "internal key required" } }, 403);
    return c.json({ sponsored: await sponsoredForExternal(ctx, await body(c)) });
  });

  // Service-to-service: may this backend/ shopper open another project? If not, a CREEM checkout link.
  app.post("/internal/entitlements/check", async (c) => {
    const key = process.env.ADS_INTERNAL_KEY;
    if (!key || c.req.header("x-internal-key") !== key) return c.json({ error: { code: "forbidden", message: "internal key required" } }, 403);
    return c.json(await checkShopper(ctx, await body(c)));
  });

  app.post("/api/webhooks/creem", async (c) => {
    const raw = await c.req.text();
    const secret = ctx.config.creem.webhookSecret;
    if (secret) {
      if (!verifySignature(raw, c.req.header("creem-signature"), secret))
        return c.json({ error: { code: "invalid_signature", message: "creem-signature does not match" } }, 401);
    } else if (ctx.creem.mode === "live") {
      return c.json({ error: { code: "webhook_secret_missing", message: "Set CREEM_WEBHOOK_SECRET" } }, 500);
    }
    const result = await processCreemEvent(ctx, JSON.parse(raw) as CreemEvent);
    return c.json({ received: true, result });
  });

  // Fake CREEM checkout pages (CREEM_MODE=fake only).
  if (ctx.creem instanceof FakeCreemGateway) {
    const fake = ctx.creem;
    app.get("/dev/checkout/:id", (c) => {
      const ch = fake.checkouts.get(c.req.param("id"));
      if (!ch) return c.text("Unknown checkout", 404);
      return c.html(devCheckoutPage(ch.id, ch.productId, ch.status));
    });
    app.post("/dev/checkout/:id/complete", async (c) => {
      const form = await c.req.parseBody().catch(() => ({}) as Record<string, string>);
      const events = fake.completeCheckout(c.req.param("id"), (form.email as string) || undefined);
      for (const e of events) await processCreemEvent(ctx, e as CreemEvent);
      const ch = fake.checkouts.get(c.req.param("id"))!;
      if ((c.req.header("accept") ?? "").includes("application/json")) return c.json({ completed: true, events: events.map((e) => e.eventType) });
      return c.redirect(ch.successUrl);
    });
    app.get("/dev/portal/:customer", (c) =>
      c.html(`<h1>Billing portal (fake)</h1><p>Customer ${c.req.param("customer").replace(/[^\w-]/g, "")}. In live mode this is CREEM's customer portal: invoices, payment method, cancel.</p>`),
    );
  }
  // Short links to checkouts (/c/:code). Public: whoever has the link can pay.
  app.get("/c/:code", async (c) => {
    const r = await resolveShortLink(ctx, c.req.param("code"));
    if (r.kind === "redirect") return c.redirect(r.url, 302);
    if (r.kind === "paid") return c.html("<h1>Already paid</h1><p>This checkout is complete. Nothing more to do.</p>");
    if (r.kind === "expired")
      return c.html("<h1>Link expired</h1><p>Ask for a new payment link (your agent can call get_checkout_link again).</p>", 410);
    return c.html("<h1>Link not found</h1>", 404);
  });
  app.get("/billing/success", (c) => c.html("<h1>Payment received</h1><p>You can close this tab. Your agent can retry its request now.</p>"));
  app.get("/seller/success", (c) => c.html("<h1>Credits purchased</h1><p>Your sponsored offers are live.</p>"));

  // ---------------------------------------------------------------- auth
  const authed = new Hono<Env>();
  authed.use("*", async (c, next) => {
    const header = c.req.header("authorization");
    const key = header?.replace(/^Bearer\s+/i, "") || c.req.header("x-api-key");
    const caller = key ? await authenticate(ctx, key) : null;
    if (!caller)
      throw new ApiError(401, "unauthorized", "Missing or invalid API key.", {
        hint: "Agents: POST /api/agents/register to get a key instantly. Send it as Authorization: Bearer <key>.",
      });
    c.set("caller", caller);
    await next();
  });

  authed.get("/me", async (c) => {
    const caller = c.get("caller");
    return c.json({ account: accountView(caller.account), slots: await slotSummary(ctx, caller.account), actor: caller.actor });
  });
  authed.post("/api-keys", async (c) => {
    const caller = c.get("caller");
    requireHuman(caller, "Issuing API keys");
    const b = await body<{ label?: string; actor?: "human" | "agent" }>(c);
    const { id, key } = await issueApiKey(ctx, caller.account.id, b.actor === "human" ? "human" : "agent", b.label);
    return c.json({ id, api_key: key, actor: b.actor === "human" ? "human" : "agent", mcp: { url: `${ctx.config.publicUrl}/mcp`, header: `Authorization: Bearer ${key}` } }, 201);
  });

  // Projects
  authed.get("/projects", async (c) => c.json({ projects: await listProjects(ctx, c.get("caller")) }));
  authed.post("/projects", async (c) => c.json(await createProject(ctx, c.get("caller"), await body(c), c.req.header("idempotency-key")), 201));
  authed.get("/projects/:id", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    return c.json(projectView(caller, p));
  });
  authed.patch("/projects/:id", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    return c.json(await updateProject(ctx, caller, p, await body(c)));
  });
  authed.post("/projects/:id/chat", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    return c.json(await chat(ctx, caller, p, await body(c)));
  });
  authed.get("/projects/:id/messages", async (c) => {
    const p = await loadProject(ctx, c.get("caller"), c.req.param("id"));
    return c.json({ messages: await listMessages(ctx, p) });
  });
  authed.get("/projects/:id/candidates", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    return c.json(await listCandidates(ctx, caller, p, { includeRejected: c.req.query("include_rejected") === "true" }));
  });
  authed.post("/projects/:id/purchase", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    const { tier, term_days = 30, extend = false } = await body<{ tier?: Tier; term_days?: number; extend?: boolean }>(c);
    if (!tier || !["scout", "hunter", "concierge"].includes(tier)) throw badRequest("tier must be scout, hunter or concierge");
    if (!isPassTerm(term_days)) throw badRequest("term_days must be 30 or 90");
    const result = await purchaseTier(ctx, caller, p, tier, term_days, c.req.header("idempotency-key"), extend === true);
    const fresh = await loadProject(ctx, caller, p.id);
    return c.json({ ...result, cost: { credits: result.charged_credits }, project: projectView(caller, fresh) });
  });
  authed.post("/projects/:id/checkout", async (c) =>
    c.json(await createProjectCheckout(ctx, c.get("caller"), c.req.param("id"), await body(c)), 201),
  );
  authed.post("/projects/:id/slot", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    const { tier } = await body<{ tier?: Tier | null }>(c);
    return c.json(await assignSlot(ctx, caller, p, tier ?? null));
  });
  authed.post("/projects/:id/recheck", async (c) => {
    const caller = c.get("caller");
    const p = await loadProject(ctx, caller, c.req.param("id"));
    return c.json(await recheckProject(ctx, p, { allActive: c.req.query("all") === "true" }));
  });
  authed.get("/projects/:id/activity", async (c) => {
    const p = await loadProject(ctx, c.get("caller"), c.req.param("id"));
    const rows = await ctx.db.select().from(activities).where(eq(activities.projectId, p.id)).orderBy(desc(activities.createdAt)).limit(200);
    return c.json({ activity: rows });
  });

  // Candidates
  authed.patch("/candidates/:id", async (c) => {
    const { status } = await body<{ status?: "active" | "rejected" }>(c);
    if (status !== "active" && status !== "rejected") throw badRequest("status must be active or rejected");
    return c.json(await setCandidateStatus(ctx, c.get("caller"), c.req.param("id"), status));
  });
  authed.get("/candidates/:id/history", async (c) => {
    const days = c.req.query("days") ? Number(c.req.query("days")) : undefined;
    return c.json(await priceHistory(ctx, c.get("caller"), c.req.param("id"), days));
  });
  authed.post("/candidates/:id/track", async (c) => c.json(await startTracking(ctx, c.get("caller"), c.req.param("id"), await body(c)), 201));
  authed.delete("/candidates/:id/track", async (c) => c.json(await stopTracking(ctx, c.get("caller"), c.req.param("id"))));

  // Notifications & activity
  authed.get("/notifications", async (c) => c.json({ notifications: await listNotifications(ctx, c.get("caller"), c.req.query("unread") === "true") }));
  authed.post("/notifications/:id/read", async (c) => c.json(await markNotificationRead(ctx, c.get("caller"), c.req.param("id"))));
  authed.get("/activity", async (c) => {
    const rows = await ctx.db
      .select()
      .from(activities)
      .where(and(eq(activities.accountId, c.get("caller").account.id)))
      .orderBy(desc(activities.createdAt))
      .limit(200);
    return c.json({ activity: rows });
  });

  // Wallet & billing
  authed.get("/wallet", async (c) => c.json(await walletView(ctx, c.get("caller").account)));
  authed.patch("/wallet", async (c) => {
    const caller = c.get("caller");
    const b = await body<{ agent_spend_limit_per_project?: number }>(c);
    await setAgentSpendLimit(ctx, caller, Number(b.agent_spend_limit_per_project));
    return c.json(await walletView(ctx, caller.account));
  });
  authed.post("/billing/checkout", async (c) => c.json(await createAccountCheckout(ctx, c.get("caller"), await body(c)), 201));
  authed.post("/billing/plan/change", async (c) => {
    const { plan } = await body<{ plan?: Plan }>(c);
    if (!plan || !PLANS.includes(plan)) throw badRequest("plan must be plus or pro");
    return c.json(await changePlan(ctx, c.get("caller"), plan));
  });
  authed.post("/billing/plan/cancel", async (c) => c.json(await cancelPlan(ctx, c.get("caller"))));
  authed.post("/billing/portal", async (c) => c.json(await createPortalLink(ctx, c.get("caller"))));
  authed.get("/billing/payments/:id", async (c) => {
    const p = await getPayment(ctx, c.get("caller"), c.req.param("id"));
    return c.json({ ...p, link: await linkStats(ctx, p.id) });
  });
  authed.post("/billing/payments/:id/sync", async (c) => c.json(await syncPayment(ctx, c.get("caller"), c.req.param("id"))));

  // Sellers
  authed.post("/sellers", async (c) => c.json(await createSeller(ctx, c.get("caller"), await body(c)), 201));
  authed.get("/sellers/me", async (c) => c.json(await sellerView(ctx, await mySeller(ctx, c.get("caller")))));
  authed.get("/sellers/me/dashboard", async (c) => c.json(await sellerDashboard(ctx, await mySeller(ctx, c.get("caller")))));
  authed.post("/sellers/me/checkout", async (c) => c.json(await createSellerCheckout(ctx, c.get("caller"), await body(c)), 201));
  authed.get("/sellers/me/offers", async (c) => c.json({ offers: await listOffers(ctx, await mySeller(ctx, c.get("caller"))) }));
  authed.post("/sellers/me/offers", async (c) => c.json(await createOffer(ctx, await mySeller(ctx, c.get("caller")), await body(c)), 201));
  authed.patch("/sellers/me/offers/:id", async (c) => c.json(await updateOffer(ctx, await mySeller(ctx, c.get("caller")), c.req.param("id"), await body(c))));
  authed.get("/sellers/demand", async (c) => c.json({ demand: await demandSummary(ctx), note: "Anonymized counts of active shopping projects." }));

  app.route("/api", authed);

  mountMcp(app, ctx);
  return app;
}
