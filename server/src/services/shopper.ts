import { and, eq } from "drizzle-orm";
import { accounts, payments } from "../db/schema";
import { PLAN_INFO } from "../domain/entitlements";
import { effectivePlan } from "./accounts";
import { createAccountCheckout, syncPayment } from "./billing";
import type { Caller, Ctx } from "./context";
import { newId } from "../domain/ids";

/**
 * Plan check for a shopper of the Python research backend (backend/). That app keeps its own users and
 * projects; here each of its users maps to one account, and its active projects count against the plan's
 * project slots (Basic: 3). Over the limit → a CREEM checkout for Plus (7-day free trial on the first one).
 */
export async function checkShopper(ctx: Ctx, input: { user_ref: string | number; name?: string; active_projects: number }) {
  const email = `shopper-${String(input.user_ref).replace(/[^\w-]/g, "")}@backend.local`;
  let [account] = await ctx.db.select().from(accounts).where(eq(accounts.email, email));
  if (!account) [account] = await ctx.db.insert(accounts).values({ id: newId("acc"), kind: "human", email, name: input.name ?? null }).returning();
  const caller: Caller = { account, actor: "human", keyId: "internal" };

  // Coming back from a checkout: fulfil it now (webhooks may not reach this server).
  const pending = await ctx.db.select().from(payments).where(and(eq(payments.accountId, account.id), eq(payments.status, "pending")));
  for (const p of pending) await syncPayment(ctx, caller, p.id).catch(() => null);
  [account] = await ctx.db.select().from(accounts).where(eq(accounts.id, account.id));
  caller.account = account;

  const plan = effectivePlan(account);
  const limit = PLAN_INFO[plan].slots.scout;
  const base = { plan, plan_name: PLAN_INFO[plan].name, limit, active_projects: input.active_projects };
  if (limit === null || input.active_projects < limit) return { ok: true, ...base };

  const co = await createAccountCheckout(ctx, caller, { product: "plan_plus_monthly" });
  return {
    ok: false,
    ...base,
    reason: `${PLAN_INFO[plan].name} includes ${limit} active projects. Upgrade to Plus for unlimited projects${co.trial_days ? ` (${co.trial_days} days free)` : ""}, or archive one.`,
    checkout_url: co.checkout_url,
    short_url: co.short_url,
    payment_id: co.payment_id,
    product: co.product,
    price_cents: co.amount_cents,
    trial_days: co.trial_days ?? 0,
  };
}
