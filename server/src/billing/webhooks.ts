import { eq } from "drizzle-orm";
import { accounts, payments, projects, sellers, webhookEvents, type Account } from "../db/schema";
import { isPassTerm, PLAN_INFO, TIERS, type PassTerm, type Plan, type Tier } from "../domain/entitlements";
import { logActivity, type Ctx } from "../services/context";
import { reconcileSlots } from "../services/projects";
import { fundSeller } from "../services/sellers";
import { applyPass, grantWalletCredits } from "../services/wallet";
import { CATALOG } from "./catalog";

/** Minimal shape of a CREEM webhook event. See https://docs.creem.io/code/webhooks */
export interface CreemEvent {
  id: string;
  eventType: string;
  created_at?: number;
  object: Record<string, any>;
}

const idOf = (v: unknown): string | undefined => (typeof v === "string" ? v : (v as { id?: string } | undefined)?.id);

/**
 * Applies a CREEM event exactly once (deduplicated by event id).
 * Returns "duplicate" when the event was already processed.
 */
export async function processCreemEvent(ctx: Ctx, event: CreemEvent): Promise<"processed" | "duplicate" | "ignored"> {
  const [fresh] = await ctx.db
    .insert(webhookEvents)
    .values({ id: event.id, type: event.eventType })
    .onConflictDoNothing()
    .returning();
  if (!fresh) return "duplicate";

  try {
    const handled = await dispatch(ctx, event);
    await ctx.db.update(webhookEvents).set({ processedAt: new Date() }).where(eq(webhookEvents.id, event.id));
    return handled ? "processed" : "ignored";
  } catch (e) {
    // Let CREEM retry: forget the event so the retry is processed again.
    await ctx.db.delete(webhookEvents).where(eq(webhookEvents.id, event.id));
    throw e;
  }
}

async function dispatch(ctx: Ctx, event: CreemEvent): Promise<boolean> {
  const o = event.object ?? {};
  switch (event.eventType) {
    case "checkout.completed":
      return onCheckoutCompleted(ctx, o);
    case "subscription.active":
    case "subscription.paid":
    case "subscription.update":
    case "subscription.trialing":
    case "subscription.past_due":
    case "subscription.unpaid":
    case "subscription.canceled":
    case "subscription.scheduled_cancel":
    case "subscription.expired":
      return onSubscription(ctx, event.eventType, o);
    case "customer_credits.exhausted":
      return onCreditsExhausted(ctx, o);
    default:
      return false;
  }
}

async function accountById(ctx: Ctx, id: string | undefined): Promise<Account | null> {
  if (!id) return null;
  const [a] = await ctx.db.select().from(accounts).where(eq(accounts.id, id));
  return a ?? null;
}

async function onCheckoutCompleted(ctx: Ctx, o: Record<string, any>) {
  const meta: Record<string, string> = o.metadata ?? {};
  const customerId = idOf(o.customer);
  const productKey = ctx.catalog.keyForProductId(idOf(o.product));
  // A payment is fulfilled once, whether by webhook or by a manual sync.
  const [payment] = await ctx.db.select().from(payments).where(eq(payments.creemCheckoutId, o.id));
  if (payment?.status === "completed") return true;
  await ctx.db
    .update(payments)
    .set({ status: "completed", completedAt: new Date(), amountCents: o.order?.amount ?? null, currency: o.order?.currency ?? null })
    .where(eq(payments.creemCheckoutId, o.id));

  if (meta.kind === "seller_credits" && meta.seller_id && customerId) {
    const credits = (CATALOG.seller_credits_100.grants.sellerCredits ?? 0) * (o.units ?? 1);
    await fundSeller(ctx, meta.seller_id, customerId, credits, `seller-topup:${o.id}`);
    return true;
  }

  const account = await accountById(ctx, meta.account_id);
  if (!account) return false;
  if (customerId && account.creemCustomerId !== customerId) {
    await ctx.db.update(accounts).set({ creemCustomerId: customerId }).where(eq(accounts.id, account.id));
    account.creemCustomerId = customerId;
  }

  if (meta.kind === "wallet_topup") {
    const credits = (CATALOG.wallet_credits_100.grants.walletCredits ?? 0) * (o.units ?? 1);
    await grantWalletCredits(ctx, account, credits, "Wallet top-up", `wallet-topup:${o.id}`);
    await logActivity(ctx, { accountId: account.id, actor: "human", type: "wallet.topped_up", summary: `Wallet topped up with ${credits} credits` });
    return true;
  }

  if (meta.kind === "project_pass" && meta.project_id) {
    const [project] = await ctx.db.select().from(projects).where(eq(projects.id, meta.project_id));
    const pass = productKey ? CATALOG[productKey].grants.projectPass : undefined;
    const tier = (pass?.tier ?? meta.tier) as Tier;
    const term = (pass?.days ?? Number(meta.term_days)) as PassTerm;
    if (!project || project.accountId !== account.id || !TIERS.includes(tier) || !isPassTerm(term)) return false;
    const { until, extended } = await applyPass(ctx, project, tier, term);
    await logActivity(ctx, {
      accountId: account.id,
      projectId: project.id,
      actor: "human",
      type: "project.pass_paid",
      summary: `${extended ? "Extended" : "Bought"} a ${tier} pass for ${term} days by card`,
      data: { tier, term_days: term, until },
    });
    return true;
  }

  if (meta.kind === "plan") {
    const plan = (productKey && CATALOG[productKey].grants.plan) || (meta.plan as Plan);
    const sub = o.subscription ?? {};
    await setPlan(ctx, account, plan, {
      subscriptionId: idOf(sub),
      status: typeof sub.status === "string" ? sub.status : "active",
      periodEnd: sub.current_period_end_date,
    });
    return true;
  }
  return false;
}

async function setPlan(ctx: Ctx, account: Account, plan: Plan, s: { subscriptionId?: string; status: string; periodEnd?: string }) {
  const changed = account.plan !== plan;
  await ctx.db
    .update(accounts)
    .set({
      plan,
      planStatus: s.status,
      ...(s.subscriptionId && { creemSubscriptionId: s.subscriptionId }),
      ...(s.periodEnd && { planPeriodEnd: new Date(s.periodEnd) }),
    })
    .where(eq(accounts.id, account.id));
  Object.assign(account, { plan, planStatus: s.status });
  if (changed) {
    await logActivity(ctx, { accountId: account.id, actor: "system", type: "plan.changed", summary: `Plan is now ${PLAN_INFO[plan].name}` });
    await reconcileSlots(ctx, account.id, plan);
  }
}

async function onSubscription(ctx: Ctx, type: string, o: Record<string, any>) {
  const subscriptionId = idOf(o);
  const customerId = idOf(o.customer);
  let account = await accountById(ctx, o.metadata?.account_id);
  if (!account && subscriptionId) [account] = await ctx.db.select().from(accounts).where(eq(accounts.creemSubscriptionId, subscriptionId));
  if (!account && customerId) [account] = await ctx.db.select().from(accounts).where(eq(accounts.creemCustomerId, customerId));
  if (!account) return false;
  if (customerId && !account.creemCustomerId) {
    await ctx.db.update(accounts).set({ creemCustomerId: customerId }).where(eq(accounts.id, account.id));
    account.creemCustomerId = customerId;
  }

  const productKey = ctx.catalog.keyForProductId(idOf(o.product));
  const planFromProduct = productKey ? CATALOG[productKey].grants.plan : undefined;
  const status = type === "subscription.expired" ? "expired" : (o.status as string) ?? type.split(".")[1];

  if (type === "subscription.expired") {
    await setPlan(ctx, account, "free", { status: "expired" });
    return true;
  }
  await setPlan(ctx, account, planFromProduct ?? account.plan, {
    subscriptionId,
    status,
    periodEnd: o.current_period_end_date,
  });
  return true;
}

async function onCreditsExhausted(ctx: Ctx, o: Record<string, any>) {
  const accountId = o.account_id ?? o.customer_credits_account_id ?? o.id;
  if (!accountId) return false;
  const res = await ctx.db.update(sellers).set({ status: "out_of_credits" }).where(eq(sellers.creditAccountId, accountId)).returning();
  return res.length > 0;
}
