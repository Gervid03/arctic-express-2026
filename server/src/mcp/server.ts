import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { WebStandardStreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js";
import type { Hono } from "hono";
import { z } from "zod";
import type { Ctx } from "../services/context";

/**
 * MCP server at /mcp (Streamable HTTP, stateless).
 * Every tool is a thin call into the REST API, so MCP and REST share one code path
 * (same auth, same tier checks, same payment_required errors).
 *
 * Auth: `Authorization: Bearer <api_key>` on the MCP connection. Clients that cannot
 * set headers may pass `api_key` as a tool argument instead.
 */
export function mountMcp(app: Hono<any>, ctx: Ctx) {
  app.all("/mcp", async (c) => {
    const headerKey = c.req.header("authorization")?.replace(/^Bearer\s+/i, "") || c.req.header("x-api-key");
    const server = buildServer(app, ctx, headerKey);
    const transport = new WebStandardStreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
    await server.connect(transport);
    return transport.handleRequest(c.req.raw);
  });
}

type Json = Record<string, unknown>;

function buildServer(app: Hono<any>, ctx: Ctx, headerKey: string | undefined) {
  const server = new McpServer(
    { name: "arctic-express", version: "0.1.0" },
    {
      instructions:
        "Shopping research service. Typical flow: create_project → chat (answer the structured `questions` yourself when you can) → get_candidates → " +
        "get_price_history / track_candidate. If a tool returns status `payment_required`, read `options`: prefer assign_slot when the human's plan has a free slot, " +
        "then purchase_tier when the wallet is funded, otherwise give the user the checkout link from get_checkout_link. No API key yet? Call register_agent.",
    },
  );

  async function call(method: string, path: string, args: { api_key?: string } & Json = {}, payload?: unknown, headers: Record<string, string> = {}) {
    const key = args.api_key || headerKey;
    const res = await app.request(path, {
      method,
      headers: { "content-type": "application/json", ...(key && { authorization: `Bearer ${key}` }), ...headers },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
    const data = (await res.json().catch(() => ({}))) as Json;
    if (!res.ok) {
      const err = (data.error ?? {}) as Json;
      const status = res.status === 402 ? "payment_required" : "error";
      return {
        isError: res.status !== 402,
        content: [{ type: "text" as const, text: JSON.stringify({ status, http_status: res.status, ...err }, null, 2) }],
        structuredContent: { status, http_status: res.status, ...err },
      };
    }
    return { content: [{ type: "text" as const, text: JSON.stringify(data, null, 2) }], structuredContent: data };
  }

  const apiKey = { api_key: z.string().optional().describe("Only if your client cannot send an Authorization header.") };
  const tier = z.enum(["scout", "hunter", "concierge"]);

  server.registerTool(
    "register_agent",
    {
      title: "Register as an agent",
      description: "Get an API key instantly (no signup). Returns a claim_url for your human. Then reconnect with Authorization: Bearer <api_key> or pass api_key to tools.",
      inputSchema: { name: z.string().optional().describe("Your agent's name, shown to the human") },
    },
    async ({ name }) => call("POST", "/api/agents/register", {}, { name }),
  );

  server.registerTool(
    "get_pricing",
    { title: "Pricing and entitlements", description: "Machine-readable tiers, plans, credit prices and what each tier unlocks.", inputSchema: {} },
    async () => call("GET", "/api/pricing"),
  );

  server.registerTool(
    "get_account",
    {
      title: "Account, slots and wallet",
      description: "Your plan, free slots per tier, wallet balance and the per-project spend limit your human set.",
      inputSchema: { ...apiKey },
    },
    async (a) => {
      const me = await call("GET", "/api/me", a);
      if (me.isError) return me;
      const wallet = await call("GET", "/api/wallet", a);
      const data = { ...(me.structuredContent as Json), wallet: wallet.structuredContent };
      return { content: [{ type: "text" as const, text: JSON.stringify(data, null, 2) }], structuredContent: data };
    },
  );

  server.registerTool(
    "create_project",
    {
      title: "Create a shopping project",
      description:
        "Start researching something to buy. Opens at `tier` (default scout) using one of the human's plan slots, or buys a project pass with wallet credits when pay_with is 'wallet' (term_days 30 or 90). Then call chat with what the user wants.",
      inputSchema: {
        ...apiKey,
        title: z.string().describe("Short title, e.g. 'Warm winter jacket'"),
        request: z.string().optional().describe("The user's request in natural language"),
        category: z.string().optional().describe("e.g. jacket, laptop"),
        tier: tier.optional().describe("Tier to open at (default scout)"),
        pay_with: z.enum(["slot", "wallet"]).optional().describe("slot (default) uses a plan slot; wallet pays with credits"),
        term_days: z.union([z.literal(30), z.literal(90)]).optional().describe("Pass length when paying with the wallet (default 30)"),
        hard: z.record(z.string(), z.unknown()).optional().describe("Must-have conditions, e.g. {max_price_cents: 15000}"),
        soft: z.record(z.string(), z.unknown()).optional().describe("Preferences, e.g. {color: 'blue'}"),
      },
    },
    async (a) =>
      call("POST", "/api/projects", a, {
        title: a.title,
        request: a.request,
        category: a.category,
        tier: a.tier,
        pay_with: a.pay_with,
        term_days: a.term_days,
        conditions: { hard: a.hard, soft: a.soft },
      }),
  );

  server.registerTool(
    "assign_slot",
    {
      title: "Use a plan slot for a project",
      description: "Move a project onto a free slot of the given tier from the human's plan (no payment). tier null releases the slot.",
      inputSchema: { ...apiKey, project_id: z.string(), tier: tier.nullable() },
    },
    async (a) => call("POST", `/api/projects/${a.project_id}/slot`, a, { tier: a.tier }),
  );

  server.registerTool(
    "list_projects",
    { title: "List projects", description: "Your shopping projects with their tier.", inputSchema: { ...apiKey } },
    async (a) => call("GET", "/api/projects", a),
  );

  server.registerTool(
    "get_project",
    { title: "Get a project", description: "Project details, conditions, tier and entitlements.", inputSchema: { ...apiKey, project_id: z.string() } },
    async (a) => call("GET", `/api/projects/${a.project_id}`, a),
  );

  server.registerTool(
    "set_conditions",
    {
      title: "Set conditions directly",
      description: "Skip the chat: set must-have (hard) and nice-to-have (soft) conditions. Merges by default.",
      inputSchema: {
        ...apiKey,
        project_id: z.string(),
        hard: z.record(z.string(), z.unknown()).optional(),
        soft: z.record(z.string(), z.unknown()).optional(),
        replace: z.boolean().optional().describe("Replace instead of merge"),
      },
    },
    async (a) => call("PATCH", `/api/projects/${a.project_id}`, a, { conditions: { hard: a.hard, soft: a.soft }, replace_conditions: a.replace }),
  );

  server.registerTool(
    "chat",
    {
      title: "Talk to the shopping agent",
      description:
        "Send what the user wants. Returns a reply, structured `questions` (answer them via `answers` when you already know), updated conditions and candidates.",
      inputSchema: {
        ...apiKey,
        project_id: z.string(),
        message: z.string().optional(),
        answers: z.record(z.string(), z.unknown()).optional().describe("Answers keyed by question id, e.g. {warmth: 'arctic', budget: 150}"),
      },
    },
    async (a) => call("POST", `/api/projects/${a.project_id}/chat`, a, { message: a.message, answers: a.answers }),
  );

  server.registerTool(
    "get_candidates",
    {
      title: "Get candidates",
      description: "Ranked candidates with price, attributes, reason and provenance. Sponsored offers are listed separately and labeled.",
      inputSchema: { ...apiKey, project_id: z.string(), include_rejected: z.boolean().optional() },
    },
    async (a) => call("GET", `/api/projects/${a.project_id}/candidates${a.include_rejected ? "?include_rejected=true" : ""}`, a),
  );

  server.registerTool(
    "reject_candidate",
    { title: "Reject a candidate", description: "Remove a candidate from the shortlist.", inputSchema: { ...apiKey, candidate_id: z.string() } },
    async (a) => call("PATCH", `/api/candidates/${a.candidate_id}`, a, { status: "rejected" }),
  );

  server.registerTool(
    "get_price_history",
    {
      title: "Price history",
      description: "Past prices (Time Machine) with a buy/wait verdict. Requires hunter or above.",
      inputSchema: { ...apiKey, candidate_id: z.string(), days: z.number().int().positive().optional() },
    },
    async (a) => call("GET", `/api/candidates/${a.candidate_id}/history${a.days ? `?days=${a.days}` : ""}`, a),
  );

  server.registerTool(
    "track_candidate",
    {
      title: "Track a price",
      description: "Watch a candidate's price. Optionally get a signed webhook at callback_url when it drops or hits target_price_cents.",
      inputSchema: {
        ...apiKey,
        candidate_id: z.string(),
        target_price_cents: z.number().int().positive().optional(),
        callback_url: z.string().url().optional(),
      },
    },
    async (a) => call("POST", `/api/candidates/${a.candidate_id}/track`, a, { target_price_cents: a.target_price_cents, callback_url: a.callback_url }),
  );

  server.registerTool(
    "recheck_prices",
    { title: "Re-check prices now", description: "Re-read prices of tracked candidates now and report drops.", inputSchema: { ...apiKey, project_id: z.string() } },
    async (a) => call("POST", `/api/projects/${a.project_id}/recheck`, a),
  );

  server.registerTool(
    "purchase_tier",
    {
      title: "Buy a project pass with wallet credits",
      description:
        "Instantly buy a tier for one project for 30 or 90 days from the wallet, within the spend limit your human set. 30 days: scout 10, hunter 30, concierge 80 credits; 90 days costs 2.5x. Upgrading an active pass charges the difference; set extend: true to add days to an active pass of the same tier (otherwise a repeat call is free and does nothing).",
      inputSchema: { ...apiKey, project_id: z.string(), tier, term_days: z.union([z.literal(30), z.literal(90)]).optional(), extend: z.boolean().optional() },
    },
    async (a) => call("POST", `/api/projects/${a.project_id}/purchase`, a, { tier: a.tier, term_days: a.term_days ?? 30, extend: a.extend }),
  );

  server.registerTool(
    "get_checkout_link",
    {
      title: "Get a payment link for your human",
      description: "CREEM checkout link to top up the wallet (wallet_credits_100, any multiple of 100 credits at €10 per 100) or subscribe to a plan with more slots (plan_plus_monthly, plan_pro_monthly). Give the user short_url (a short link to the same checkout, easy to paste or read out); checkout_url is the full link.",
      inputSchema: {
        ...apiKey,
        product: z.enum(["wallet_credits_100", "plan_plus_monthly", "plan_pro_monthly"]),
        credits: z.number().int().optional().describe("For wallet_credits_100: how many credits, a multiple of 100 (default 100)"),
      },
    },
    async (a) => call("POST", "/api/billing/checkout", a, { product: a.product, credits: a.credits }),
  );

  server.registerTool(
    "get_project_checkout_link",
    {
      title: "Get a card payment link for one project pass",
      description: "CREEM checkout for a tier on one project for 30 or 90 days, paid once by card (no wallet needed). Give the user short_url.",
      inputSchema: { ...apiKey, project_id: z.string(), tier, term_days: z.union([z.literal(30), z.literal(90)]).optional() },
    },
    async (a) => call("POST", `/api/projects/${a.project_id}/checkout`, a, { tier: a.tier, term_days: a.term_days ?? 30 }),
  );

  server.registerTool(
    "list_notifications",
    { title: "Notifications", description: "Price drops and target hits.", inputSchema: { ...apiKey, unread_only: z.boolean().optional() } },
    async (a) => call("GET", `/api/notifications${a.unread_only ? "?unread=true" : ""}`, a),
  );

  void ctx;
  return server;
}
