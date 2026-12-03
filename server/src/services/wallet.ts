import { and, eq, sql } from "drizzle-orm";
import { InsufficientCreditsError } from "../billing/creem";
import { accounts, projects, walletSpend, type Account, type Project } from "../db/schema";
import { TIER_CREDIT_PRICE, tierRank, upgradeCost, type Tier } from "../domain/entitlements";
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
    top_up: { product: "wallet_credits_200", call: "POST /api/billing/checkout {\"product\":\"wallet_credits_200\"}" },
  };
}

/** Options an agent can take when it lacks a tier. Included in every payment_required error. */
export function paymentOptions(project: Project, target: Tier) {
  return [
    {
      method: "wallet",
      description: `Unlock ${target} for this project with wallet credits (no human needed if the wallet is funded).`,
      cost_credits: upgradeCost(project.purchasedTier, target),
      call: { method: "POST", path: `/api/projects/${project.id}/purchase`, body: { tier: target } },
      mcp_tool: "purchase_tier",
    },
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
 * Agent-friendly payment: unlock a tier for one project by debiting wallet credits.
 * Idempotent per (project, tier) unless the caller supplies its own Idempotency-Key.
 */
export async function purchaseTier(
  ctx: Ctx,
  caller: Caller,
  project: Project,
  currentTier: Tier | null,
  target: Tier,
  idempotencyKey?: string,
) {
  if (currentTier && tierRank(currentTier) >= tierRank(target)) {
    return { charged_credits: 0, tier: currentTier, note: `Project already has ${currentTier}.` };
  }
  const cost = upgradeCost(project.purchasedTier, target);
  const key = idempotencyKey ? `tier:${project.id}:${idempotencyKey}` : `tier:${project.id}:${target}`;

  // Replay of an earlier successful purchase → return the same result.
  const [prior] = await ctx.db.select().from(walletSpend).where(eq(walletSpend.idempotencyKey, key));
  if (prior) return { charged_credits: prior.amount, tier: target, replay: true };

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
  const topUp = { method: "POST", path: "/api/billing/checkout", body: { product: "wallet_credits_200" }, mcp_tool: "get_checkout_link" };
  if (!walletId) {
    throw new ApiError(402, "wallet_empty", "The wallet has never been funded. A human needs to top it up once.", {
      cost_credits: cost,
      top_up: topUp,
    });
  }

  let transactionId: string;
  try {
    ({ transactionId } = await ctx.creem.debit(walletId, cost, `Unlock ${target} for project ${project.id}`, key));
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
    reason: `tier:${target}`,
    idempotencyKey: key,
    creemTransactionId: transactionId,
    actor: caller.actor,
  });
  await ctx.db.update(projects).set({ purchasedTier: target, updatedAt: new Date() }).where(and(eq(projects.id, project.id)));
  await logActivity(ctx, {
    accountId: account.id,
    projectId: project.id,
    actor: caller.actor,
    type: "project.tier_purchased",
    summary: `${caller.actor === "agent" ? "Agent" : "You"} unlocked ${target} (−${cost} credits)`,
    data: { tier: target, cost_credits: cost, list_price: TIER_CREDIT_PRICE[target] },
  });
  return { charged_credits: cost, tier: target, creem_transaction_id: transactionId };
}
