import { and, eq, isNull } from "drizzle-orm";
import { accounts, apiKeys, projects, sellers, type Account } from "../db/schema";
import { PLAN_INFO, type Plan } from "../domain/entitlements";
import { ApiError, badRequest } from "../domain/errors";
import { newId, newSecret, sha256 } from "../domain/ids";
import { logActivity, type Caller, type Ctx } from "./context";

export async function issueApiKey(ctx: Ctx, accountId: string, actor: "human" | "agent", label?: string) {
  const key = newSecret(actor === "agent" ? "ae_agent" : "ae_user");
  const id = newId("key");
  await ctx.db.insert(apiKeys).values({ id, accountId, keyHash: sha256(key), prefix: key.slice(0, 12), actor, label });
  return { id, key };
}

export async function authenticate(ctx: Ctx, key: string): Promise<Caller | null> {
  const [row] = await ctx.db
    .select()
    .from(apiKeys)
    .innerJoin(accounts, eq(apiKeys.accountId, accounts.id))
    .where(and(eq(apiKeys.keyHash, sha256(key)), isNull(apiKeys.revokedAt)));
  if (!row) return null;
  await ctx.db.update(apiKeys).set({ lastUsedAt: new Date() }).where(eq(apiKeys.id, row.api_keys.id));
  return { account: row.accounts, actor: row.api_keys.actor, keyId: row.api_keys.id };
}

/**
 * Agent self-onboarding: no email, no signup. Mirrors CREEM's keyless sandbox.
 * The account starts on the free plan; a human can claim it later.
 */
export async function registerAgent(ctx: Ctx, input: { name?: string }) {
  const id = newId("acc");
  const claimToken = newSecret("claim");
  await ctx.db.insert(accounts).values({
    id,
    kind: "agent",
    name: input.name ?? "Unnamed agent",
    claimTokenHash: sha256(claimToken),
  });
  const { key } = await issueApiKey(ctx, id, "agent", input.name ?? "self-registered");
  await logActivity(ctx, { accountId: id, actor: "agent", type: "agent.registered", summary: `Agent "${input.name ?? "Unnamed agent"}" registered itself` });
  return {
    account_id: id,
    api_key: key,
    claim_token: claimToken,
    claim_url: `${ctx.config.publicUrl}/claim?token=${encodeURIComponent(claimToken)}`,
    plan: "free" as Plan,
    slots: PLAN_INFO.free.slots,
    next_steps: [
      "Send the api_key as `Authorization: Bearer <api_key>` on every request (REST or MCP).",
      "Give claim_url to your human so they can take ownership, top up the wallet and set your spend limit.",
      "POST /api/projects to start shopping. GET /api/pricing to see what each tier unlocks.",
    ],
  };
}

/** Hackathon sign-in: email only. Replace with Supabase Auth (or similar) before going live. */
export async function demoLogin(ctx: Ctx, input: { email: string; name?: string }) {
  const email = input.email.trim().toLowerCase();
  if (!/^[^@\s]+@[^@\s]+$/.test(email)) throw badRequest("A valid email is required");
  let [acc] = await ctx.db.select().from(accounts).where(eq(accounts.email, email));
  if (!acc) {
    [acc] = await ctx.db.insert(accounts).values({ id: newId("acc"), kind: "human", email, name: input.name ?? null }).returning();
  }
  const { key } = await issueApiKey(ctx, acc.id, "human", "web session");
  return { account_id: acc.id, api_key: key };
}

/**
 * A human takes over an agent-created account. If the human already has an account,
 * the agent's projects and keys move into it; otherwise the agent account becomes theirs.
 */
export async function claimAccount(ctx: Ctx, input: { claim_token: string; email: string; name?: string }) {
  const email = input.email.trim().toLowerCase();
  const [agentAcc] = await ctx.db.select().from(accounts).where(eq(accounts.claimTokenHash, sha256(input.claim_token)));
  if (!agentAcc || agentAcc.claimedAt) throw new ApiError(404, "invalid_claim_token", "Claim token is invalid or already used");

  const [existing] = await ctx.db.select().from(accounts).where(eq(accounts.email, email));
  let ownerId = agentAcc.id;
  if (existing) {
    ownerId = existing.id;
    await ctx.db.update(projects).set({ accountId: ownerId }).where(eq(projects.accountId, agentAcc.id));
    await ctx.db.update(apiKeys).set({ accountId: ownerId }).where(eq(apiKeys.accountId, agentAcc.id));
    await ctx.db.update(sellers).set({ accountId: ownerId }).where(eq(sellers.accountId, agentAcc.id));
    await ctx.db.update(accounts).set({ claimedAt: new Date(), claimTokenHash: null }).where(eq(accounts.id, agentAcc.id));
  } else {
    await ctx.db
      .update(accounts)
      .set({ kind: "human", email, name: input.name ?? agentAcc.name, claimedAt: new Date(), claimTokenHash: null })
      .where(eq(accounts.id, agentAcc.id));
  }
  const { key } = await issueApiKey(ctx, ownerId, "human", "claimed");
  await logActivity(ctx, { accountId: ownerId, actor: "human", type: "account.claimed", summary: `${email} claimed the agent account` });
  return { account_id: ownerId, api_key: key, merged: Boolean(existing) };
}

/** The plan that applies right now (a canceled plan stays until its period ends). */
export function effectivePlan(account: Account, now = new Date()): Plan {
  if (account.plan === "free") return "free";
  if (account.planStatus === "expired") return "free";
  if ((account.planStatus === "canceled" || account.planStatus === "scheduled_cancel") && account.planPeriodEnd && account.planPeriodEnd < now)
    return "free";
  return account.plan;
}

export async function getAccount(ctx: Ctx, id: string) {
  const [acc] = await ctx.db.select().from(accounts).where(eq(accounts.id, id));
  return acc ?? null;
}

export function accountView(account: Account) {
  const plan = effectivePlan(account);
  return {
    id: account.id,
    kind: account.kind,
    email: account.email,
    name: account.name,
    claimed: account.kind === "human",
    plan,
    plan_status: account.planStatus ?? (plan === "free" ? null : "active"),
    plan_period_end: account.planPeriodEnd,
    plan_name: PLAN_INFO[plan].name,
    plan_slots: PLAN_INFO[plan].slots,
    agent_spend_limit_per_project: account.agentSpendLimitPerProject,
  };
}

export function requireHuman(caller: Caller, what: string) {
  if (caller.actor !== "human")
    throw new ApiError(403, "human_required", `${what} must be done by a human (agent keys cannot do this).`, {
      hint: "Ask your human to do this in the web app or with a human API key.",
    });
}
