import { and, eq, sql } from "drizzle-orm";
import { InsufficientCreditsError } from "../billing/creem";
import { accounts, projects, walletSpend, type Account, type Project } from "../db/schema";
import { activePass, MIN_CARD_PASS_CENTS, passPriceCredits, tierRank, upgradeCost, type PassTerm, type Tier } from "../domain/entitlements";
import { ApiError } from "../domain/errors";
import { newId } from "../domain/ids";
import { logActivity, type Caller, type Ctx } from "./context";

export const WALLET_ACCOUNT_NAME = "wallet";

/** Create (or find) the CREEM credit account that backs this customer's wallet. */
export async function ensureWalletAccount(ctx: Ctx, account: Account): Promise<string | null> {
  if (account.walletAccountId) return account.walletAccountId;
  if (!account.creemCustomerId) return null;
  const { id } = await ctx.creem.createCreditAccount(account.creemCustomerId, WALLET_ACCOUNT_NAME, "credits");
  await ctx.db.update(accounts).set({ walletAccountId: id }).where(eq(accounts.id, account.id));
  account.walletAccountId = id;
  return id;
}

export async function grantWalletCredits(ctx: Ctx, account: Account, amount: number, reason: string, idempotencyKey: string) {
  const walletId = await ensureWalletAccount(ctx, account);
  if (!walletId) throw new Error(`account ${account.id} has no CREEM customer yet`);
  await ctx.creem.credit(walletId, amount, reason, idempotencyKey);
}

export async function spentOnProject(ctx: Ctx, projectId: string) {
  const [r] = await ctx.db
    .select({ total: sql<number>`coalesce(sum(${walletSpend.amount}), 0)::int` })
    .from(walletSpend)
    .where(eq(walletSpend.projectId, projectId));
  return Number(r?.total ?? 0);
}

export async function walletView(ctx: Ctx, account: Account) {
  const balance = account.walletAccountId ? await ctx.creem.getBalance(account.walletAccountId) : 0;
  return {
    balance_credits: balance,
    credit_value_cents: 10,
    agent_spend_limit_per_project: account.agentSpendLimitPerProject,
    funded: Boolean(account.walletAccountId),
    top_up: { product: "wallet_credits_100", call: "POST /api/billing/checkout {\"product\":\"wallet_credits_100\",\"credits\":200}", note: "Any multiple of 100 credits (€10 per 100)." },
  };
}

/** Options an agent can take when it lacks a tier. Included in every payment_required error. */
export function paymentOptions(project: Project, target: Tier) {
  return [
    {
      method: "wallet",
      description: `Buy a ${target} pass for this project with wallet credits (30 or 90 days; no human needed if the wallet is funded).`,
      cost_credits: upgradeCost(activePass(project), target, 30),
      cost_credits_90_days: upgradeCost(activePass(project), target, 90),
      call: { method: "POST", path: `/api/projects/${project.id}/purchase`, body: { tier: target, term_days: 30 } },
      mcp_tool: "purchase_tier",
    },
    ...(passPriceCredits(target, 30) * 10 >= MIN_CARD_PASS_CENTS ? [{
      method: "checkout",
      description: `A human buys a ${target} pass for this project by card (one-time, 30 or 90 days).`,
      price_cents: passPriceCredits(target, 30) * 10,
      call: { method: "POST", path: `/api/projects/${project.id}/checkout`, body: { tier: target, term_days: 30 } },
      mcp_tool: "get_project_checkout_link",
    }] : []),
    {
      method: "slot",
      description: `Put this project on a free ${target} slot from the human's plan (POST /api/projects/${project.id}/slot).`,
      call: { method: "POST", path: `/api/projects/${project.id}/slot`, body: { tier: target } },
      mcp_tool: "assign_slot",
    },
    {
      method: "subscription",
      description: `A human subscribes to ${target === "concierge" ? "Pro" : "Plus"} to get ${target} slots.`,
      call: { method: "POST", path: "/api/billing/checkout", body: { product: target === "concierge" ? "plan_pro_monthly" : "plan_plus_monthly" } },
      mcp_tool: "get_checkout_link",
    },
  ];
}

/**
 * Applies a project pass. Same tier as an active pass → extends it; otherwise the
 * project gets the tier for a fresh term. Returns the new end date.
 */
export async function applyPass(ctx: Ctx, project: Project, tier: Tier, term: PassTerm) {
  const now = new Date();
  const extending = activePass(project, now) === tier && project.purchasedUntil;
  const from = extending ? project.purchasedUntil! : now;
  const until = new Date(from.getTime() + term * 24 * 3600 * 1000);
  await ctx.db.update(projects).set({ purchasedTier: tier, purchasedUntil: until, updatedAt: now }).where(eq(projects.id, project.id));
  Object.assign(project, { purchasedTier: tier, purchasedUntil: until });
  return { until, extended: Boolean(extending) };
}

/**
 * Agent-friendly payment: buy a project pass (tier for 30 or 90 days) with wallet credits.
 * Idempotent per project state unless the caller supplies its own Idempotency-Key.
 */
export async function purchaseTier(
  ctx: Ctx,
  caller: Caller,
  project: Project,
  target: Tier,
  term: PassTerm = 30,
  idempotencyKey?: string,
  /** Buying the tier the project already has is a no-op unless this is set (so retries never charge twice). */
  extend = false,
) {
  if (project.slotTier && tierRank(project.slotTier) >= tierRank(target)) {
    return { charged_credits: 0, tier: project.slotTier, note: `The project's ${project.slotTier} slot already covers ${target}.` };
  }
  const current = activePass(project);
  if (current === target && !extend) {
    return {
      charged_credits: 0,
      tier: current,
      active_until: project.purchasedUntil,
      note: `Project already has a ${current} pass. Send "extend": true to add ${term} days.`,
    };
  }
  if (current && tierRank(current) > tierRank(target)) {
    return { charged_credits: 0, tier: current, active_until: project.purchasedUntil, note: `Project already has a ${current} pass.` };
  }
  const cost = upgradeCost(current, target, term);
  // The project state is part of the default key: a retry replays, a later extension is a new purchase.
  const state = current ? `${current}:${project.purchasedUntil?.toISOString()}` : "none";
  const key = idempotencyKey ? `tier:${project.id}:${idempotencyKey}` : `pass:${project.id}:${target}:${term}:${state}`;

  // Replay of an earlier successful purchase → return the same result.
  const [prior] = await ctx.db.select().from(walletSpend).where(eq(walletSpend.idempotencyKey, key));
  if (prior) return { charged_credits: prior.amount, tier: target, active_until: project.purchasedUntil, replay: true };

  const account = caller.account;
  if (caller.actor === "agent") {
    const spent = await spentOnProject(ctx, project.id);
    if (spent + cost > account.agentSpendLimitPerProject) {
      throw new ApiError(402, "budget_exceeded", "This purchase would exceed the per-project spend limit your human set for agents.", {
        cost_credits: cost,
        spent_on_project: spent,
        limit: account.agentSpendLimitPerProject,
        hint: "Ask your human to raise the limit (PATCH /api/wallet) or to subscribe to a plan.",
      });
    }
  }

  const walletId = account.walletAccountId;
  const topUp = { method: "POST", path: "/api/billing/checkout", body: { product: "wallet_credits_100", credits: 100 }, mcp_tool: "get_checkout_link" };
  if (!walletId) {
    throw new ApiError(402, "wallet_empty", "The wallet has never been funded. A human needs to top it up once.", {
      cost_credits: cost,
      top_up: topUp,
    });
  }

  let transactionId: string;
  try {
    ({ transactionId } = await ctx.creem.debit(walletId, cost, `${target} pass (${term} days) for project ${project.id}`, key));
  } catch (e) {
    if (e instanceof InsufficientCreditsError) {
      const balance = await ctx.creem.getBalance(walletId);
      throw new ApiError(402, "insufficient_credits", "Not enough wallet credits.", { cost_credits: cost, balance_credits: balance, top_up: topUp });
    }
    throw e;
  }

  await ctx.db.insert(walletSpend).values({
    id: newId("spend"),
    accountId: account.id,
    projectId: project.id,
    amount: cost,
    reason: `pass:${target}:${term}d`,
    idempotencyKey: key,
    creemTransactionId: transactionId,
    actor: caller.actor,
  });
  const { until, extended } = await applyPass(ctx, project, target, term);
  await logActivity(ctx, {
    accountId: account.id,
    projectId: project.id,
    actor: caller.actor,
    type: "project.tier_purchased",
    summary: `${caller.actor === "agent" ? "Agent" : "You"} ${extended ? "extended" : "bought"} a ${target} pass for ${term} days (−${cost} credits)`,
    data: { tier: target, term_days: term, cost_credits: cost, list_price: passPriceCredits(target, term), until },
  });
  return { charged_credits: cost, tier: target, term_days: term, active_until: until, extended, creem_transaction_id: transactionId };
}
