import { and, eq } from "drizzle-orm";
import { CATALOG, passProductKey, type ProductKey } from "../billing/catalog";
import { processCreemEvent } from "../billing/webhooks";
import { accounts, payments } from "../db/schema";
import { activePass, CREDIT_VALUE_CENTS, isPassTerm, MIN_CARD_PASS_CENTS, passPriceCredits, PLAN_INFO, TIERS, tierRank, type Plan, type Tier } from "../domain/entitlements";
import { ApiError, badRequest } from "../domain/errors";
import { newId } from "../domain/ids";
import { effectivePlan, requireHuman } from "./accounts";
import { logActivity, type Caller, type Ctx } from "./context";
import { loadProject, reconcileSlots } from "./projects";
import { createShortLink } from "./links";
import { mySeller } from "./sellers";

async function startCheckout(
  ctx: Ctx,
  input: {
    productKey: ProductKey;
    accountId?: string;
    sellerId?: string;
    metadata: Record<string, string>;
    units?: number;
    successPath: string;
    email?: string | null;
    trialDays?: number;
    createdBy?: "human" | "agent";
  },
) {
  const productId = ctx.catalog.productId(input.productKey, ctx.creem.mode === "fake");
  const paymentId = newId("pay");
  const checkout = await ctx.creem.createCheckout({
    productId,
    requestId: paymentId,
    metadata: { ...input.metadata, payment_id: paymentId },
    successUrl: `${ctx.config.publicUrl}${input.successPath}`,
    customerEmail: input.email ?? undefined,
    units: input.units,
    trialPeriodDays: input.trialDays,
  });
  await ctx.db.insert(payments).values({
    id: paymentId,
    accountId: input.accountId ?? null,
    sellerId: input.sellerId ?? null,
    productKey: input.productKey,
    creemCheckoutId: checkout.id,
  });
  const link = await createShortLink(ctx, {
    targetUrl: checkout.checkoutUrl,
    accountId: input.accountId,
    paymentId,
    createdBy: input.createdBy,
  });
  const spec = CATALOG[input.productKey];
  return {
    payment_id: paymentId,
    checkout_id: checkout.id,
    checkout_url: checkout.checkoutUrl,
    // Same checkout, easier to hand over in chat, SMS or voice. Clicks are counted.
    short_url: link.url,
    short_url_expires_at: link.expiresAt.toISOString(),
    product: input.productKey,
    amount_cents: spec.priceCents * (input.units ?? 1),
    currency: spec.currency,
    ...(input.trialDays ? { trial_days: input.trialDays, due_today_cents: 0 } : {}),
    instructions: "Open checkout_url in a browser and pay. Access is granted automatically when CREEM confirms the payment.",
  };
}

/**
 * Checkout for plans and wallet top-ups. Agents may request the link (to hand to
 * their human), but cannot complete card payments themselves.
 */
export async function createAccountCheckout(ctx: Ctx, caller: Caller, input: { product: string; units?: number; credits?: number }) {
  // Old name for a 200-credit top-up.
  if (input.product === "wallet_credits_200") input = { product: "wallet_credits_100", credits: 200 };
  const key = input.product as ProductKey;
  if (!["plan_plus_monthly", "plan_pro_monthly", "wallet_credits_100"].includes(key))
    throw badRequest("product must be plan_plus_monthly, plan_pro_monthly or wallet_credits_100 (project passes: POST /api/projects/{id}/checkout)");

  const account = caller.account;
  if (key.startsWith("plan_")) {
    const plan = CATALOG[key].grants.plan!;
    const current = effectivePlan(account);
    if (current !== "free" && account.creemSubscriptionId)
      throw new ApiError(409, "already_subscribed", `Already on the ${current} plan. Use POST /api/billing/plan/change to switch.`, {
        current_plan: current,
      });
    // The trial is for first-time subscribers only.
    const trialDays = account.creemSubscriptionId ? 0 : PLAN_INFO[plan].trialDays;
    return startCheckout(ctx, {
      createdBy: caller.actor,
      productKey: key,
      accountId: account.id,
      trialDays,
      metadata: { kind: "plan", account_id: account.id, plan, ...(trialDays ? { trial_days: String(trialDays) } : {}) },
      successPath: "/billing/success",
      email: account.email,
    });
  }
  // Wallet credits come in units of 100: `credits` must be a multiple of 100 (or pass `units`).
  const units = input.credits !== undefined ? input.credits / 100 : (input.units ?? 1);
  if (!Number.isInteger(units) || units < 1 || units > 100)
    throw badRequest("credits must be a multiple of 100 between 100 and 10000");
  return startCheckout(ctx, {
    createdBy: caller.actor,
    productKey: key,
    accountId: account.id,
    metadata: { kind: "wallet_topup", account_id: account.id, credits: String(units * 100) },
    units,
    successPath: "/billing/success",
    email: account.email,
  });
}

export async function createSellerCheckout(ctx: Ctx, caller: Caller, input: { units?: number }) {
  const seller = await mySeller(ctx, caller);
  return startCheckout(ctx, {
    createdBy: caller.actor,
    productKey: "seller_credits_100",
    accountId: caller.account.id,
    sellerId: seller.id,
    metadata: { kind: "seller_credits", seller_id: seller.id, account_id: caller.account.id },
    units: input.units,
    successPath: "/seller/success",
    email: caller.account.email,
  });
}

/**
 * Card checkout for one project pass (tier × 30/90 days). Agents may request the
 * link for their human. A pass of the same tier extends the current one.
 */
export async function createProjectCheckout(ctx: Ctx, caller: Caller, projectId: string, input: { tier?: string; term_days?: number }) {
  const tier = input.tier as Tier;
  const term = input.term_days ?? 30;
  if (!TIERS.includes(tier)) throw badRequest("tier must be scout, hunter or concierge");
  if (!isPassTerm(term)) throw badRequest("term_days must be 30 or 90");
  const priceCents = passPriceCredits(tier, term) * CREDIT_VALUE_CENTS;
  if (priceCents < MIN_CARD_PASS_CENTS)
    throw new ApiError(400, "use_wallet", `A ${tier} pass for ${term} days (€${(priceCents / 100).toFixed(2)}) is too small for a card payment. Buy it with wallet credits: POST /api/projects/${projectId}/purchase.`, {
      cost_credits: passPriceCredits(tier, term),
    });
  const project = await loadProject(ctx, caller, projectId);
  const current = activePass(project);
  if (current && tierRank(current) > tierRank(tier))
    throw new ApiError(409, "higher_pass_active", `This project already has a ${current} pass until ${project.purchasedUntil?.toISOString()}.`);
  return startCheckout(ctx, {
    createdBy: caller.actor,
    productKey: passProductKey(tier, term),
    accountId: caller.account.id,
    metadata: { kind: "project_pass", account_id: caller.account.id, project_id: project.id, tier, term_days: String(term) },
    successPath: "/billing/success",
    email: caller.account.email,
  });
}

/** Upgrade or downgrade an existing subscription. CREEM prorates the difference. */
export async function changePlan(ctx: Ctx, caller: Caller, plan: Plan) {
  requireHuman(caller, "Changing the plan");
  if (plan === "free") throw badRequest("To go back to free, cancel the plan: POST /api/billing/plan/cancel");
  const account = caller.account;
  if (!account.creemSubscriptionId) throw new ApiError(409, "no_subscription", "No active subscription. Start one with POST /api/billing/checkout.");
  const productKey = PLAN_INFO[plan].productKey as ProductKey;
  await ctx.creem.upgradeSubscription(account.creemSubscriptionId, ctx.catalog.productId(productKey, ctx.creem.mode === "fake"));
  // The subscription.update webhook is the source of truth; reflect it optimistically.
  await ctx.db.update(accounts).set({ plan }).where(eq(accounts.id, account.id));
  const downgraded = await reconcileSlots(ctx, account.id, plan);
  await logActivity(ctx, { accountId: account.id, actor: "human", type: "plan.change_requested", summary: `Switched plan to ${PLAN_INFO[plan].name}` });
  return {
    plan,
    slots: PLAN_INFO[plan].slots,
    downgraded_projects: downgraded,
    status: "pending_confirmation",
    note: "CREEM prorates the change; a subscription.update webhook confirms it.",
  };
}

export async function cancelPlan(ctx: Ctx, caller: Caller) {
  requireHuman(caller, "Cancelling the plan");
  const account = caller.account;
  if (!account.creemSubscriptionId) throw new ApiError(409, "no_subscription", "No active subscription.");
  await ctx.creem.cancelSubscription(account.creemSubscriptionId);
  await ctx.db.update(accounts).set({ planStatus: "canceled" }).where(eq(accounts.id, account.id));
  await logActivity(ctx, { accountId: account.id, actor: "human", type: "plan.canceled", summary: "Plan canceled (active until the period ends)" });
  return { plan: account.plan, status: "canceled", active_until: account.planPeriodEnd };
}

export async function getPayment(ctx: Ctx, caller: Caller, paymentId: string) {
  const [p] = await ctx.db.select().from(payments).where(and(eq(payments.id, paymentId), eq(payments.accountId, caller.account.id)));
  if (!p) throw new ApiError(404, "not_found", "Payment not found");
  return p;
}

/**
 * Pulls the checkout from CREEM and fulfils it if paid. Safety net for missed or
 * delayed webhooks (and for local dev, where CREEM cannot reach localhost).
 */
export async function syncPayment(ctx: Ctx, caller: Caller, paymentId: string) {
  const p = await getPayment(ctx, caller, paymentId);
  if (p.status === "completed") return { payment_id: p.id, status: p.status, synced: false };
  const checkout = await ctx.creem.getCheckout(p.creemCheckoutId!);
  if (checkout.status !== "completed") return { payment_id: p.id, status: p.status, creem_status: checkout.status, synced: false };
  await processCreemEvent(ctx, { id: `sync:${checkout.id}`, eventType: "checkout.completed", object: checkout });
  const fresh = await getPayment(ctx, caller, paymentId);
  return { payment_id: p.id, status: fresh.status, creem_status: checkout.status, synced: true };
}

/**
 * A link to CREEM's customer portal, where a human manages the payment method,
 * downloads invoices and cancels. Works for buyers and sellers alike.
 */
export async function createPortalLink(ctx: Ctx, caller: Caller) {
  requireHuman(caller, "Opening the billing portal");
  let customerId = caller.account.creemCustomerId;
  if (!customerId) {
    const seller = await mySeller(ctx, caller).catch(() => null);
    customerId = seller?.creemCustomerId ?? null;
  }
  if (!customerId)
    throw new ApiError(409, "no_customer", "No payments yet, so there is nothing to manage. Pay a checkout first (POST /api/billing/checkout).");
  return { portal_url: await ctx.creem.createPortalLink(customerId), note: "Open in a browser. The link is single-use and expires." };
}

export async function setAgentSpendLimit(ctx: Ctx, caller: Caller, limit: number) {
  requireHuman(caller, "Changing the agent spend limit");
  if (!Number.isInteger(limit) || limit < 0 || limit > 10000) throw badRequest("agent_spend_limit_per_project must be an integer 0..10000");
  await ctx.db.update(accounts).set({ agentSpendLimitPerProject: limit }).where(eq(accounts.id, caller.account.id));
  caller.account.agentSpendLimitPerProject = limit;
}
