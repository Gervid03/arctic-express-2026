import { and, desc, eq, inArray, sql } from "drizzle-orm";
import { InsufficientCreditsError } from "../billing/creem";
import { offerImpressions, offers, projects, sellers, type Offer, type Project, type Seller } from "../db/schema";
import { ENTITLEMENTS, maxTier } from "../domain/entitlements";
import { ApiError, badRequest, notFound } from "../domain/errors";
import { newId } from "../domain/ids";
import type { Caller, Ctx } from "./context";

export const SELLER_ACCOUNT_NAME = "seller-ads";
/** Credits charged per sponsored delivery (once per offer per project). */
export const CREDITS_PER_IMPRESSION = 1;

export async function createSeller(ctx: Ctx, caller: Caller, input: { name: string; website?: string }) {
  if (!input.name?.trim()) throw badRequest("name is required");
  const [existing] = await ctx.db.select().from(sellers).where(eq(sellers.accountId, caller.account.id));
  if (existing) return existing;
  const [s] = await ctx.db
    .insert(sellers)
    .values({ id: newId("sel"), accountId: caller.account.id, name: input.name.trim(), website: input.website ?? null })
    .returning();
  return s;
}

export async function mySeller(ctx: Ctx, caller: Caller): Promise<Seller> {
  const [s] = await ctx.db.select().from(sellers).where(eq(sellers.accountId, caller.account.id));
  if (!s) throw new ApiError(404, "not_a_seller", "This account has no seller profile. POST /api/sellers first.");
  return s;
}

export async function sellerView(ctx: Ctx, s: Seller) {
  const balance = s.creditAccountId ? await ctx.creem.getBalance(s.creditAccountId) : 0;
  return {
    id: s.id,
    name: s.name,
    website: s.website,
    status: s.status,
    balance_credits: balance,
    credits_per_delivery: CREDITS_PER_IMPRESSION,
    top_up: { product: "seller_credits_100", call: "POST /api/sellers/me/checkout" },
  };
}

/** Called from the webhook once the seller has paid for credits. */
export async function fundSeller(ctx: Ctx, sellerId: string, customerId: string, credits: number, idempotencyKey: string) {
  const [s] = await ctx.db.select().from(sellers).where(eq(sellers.id, sellerId));
  if (!s) throw new Error(`seller ${sellerId} not found`);
  const creditAccountId = s.creditAccountId ?? (await ctx.creem.createCreditAccount(customerId, SELLER_ACCOUNT_NAME, "deliveries")).id;
  await ctx.creem.credit(creditAccountId, credits, "Seller credit purchase", idempotencyKey);
  await ctx.db.update(sellers).set({ creemCustomerId: customerId, creditAccountId, status: "active" }).where(eq(sellers.id, sellerId));
}

export async function createOffer(
  ctx: Ctx,
  seller: Seller,
  input: { title: string; url: string; price_cents: number; currency?: string; image_url?: string; category?: string; keywords?: string[]; discount_note?: string },
) {
  if (!input.title || !input.url || !Number.isInteger(input.price_cents)) throw badRequest("title, url and integer price_cents are required");
  const [o] = await ctx.db
    .insert(offers)
    .values({
      id: newId("off"),
      sellerId: seller.id,
      title: input.title,
      url: input.url,
      priceCents: input.price_cents,
      currency: input.currency ?? "EUR",
      imageUrl: input.image_url ?? null,
      category: input.category?.toLowerCase() ?? null,
      keywords: (input.keywords ?? []).map((k) => k.toLowerCase()),
      discountNote: input.discount_note ?? null,
    })
    .returning();
  return o;
}

export async function listOffers(ctx: Ctx, seller: Seller) {
  return ctx.db.select().from(offers).where(eq(offers.sellerId, seller.id)).orderBy(desc(offers.createdAt));
}

export async function updateOffer(ctx: Ctx, seller: Seller, offerId: string, patch: { active?: boolean; price_cents?: number; discount_note?: string }) {
  const [o] = await ctx.db
    .update(offers)
    .set({
      ...(patch.active !== undefined && { active: patch.active }),
      ...(patch.price_cents !== undefined && { priceCents: patch.price_cents }),
      ...(patch.discount_note !== undefined && { discountNote: patch.discount_note }),
    })
    .where(and(eq(offers.id, offerId), eq(offers.sellerId, seller.id)))
    .returning();
  if (!o) throw notFound("Offer");
  return o;
}

function offerMatches(offer: Offer, project: Project) {
  const text = `${project.title} ${project.request ?? ""} ${project.category ?? ""}`.toLowerCase();
  const categoryHit = offer.category && project.category && offer.category === project.category.toLowerCase();
  const keywordHit = offer.keywords.some((k) => text.includes(k));
  if (!categoryHit && !keywordHit) return false;
  const max = project.conditions.hard.max_price_cents;
  return typeof max !== "number" || offer.priceCents <= max;
}

/**
 * Sponsored offers for a project. Each (offer, project) pair is charged once;
 * showing it again is free. Offers whose seller runs out of credits are skipped.
 */
export async function sponsoredFor(ctx: Ctx, project: Project, slots: number) {
  if (slots <= 0) return [];
  const rows = await ctx.db
    .select({ offer: offers, seller: sellers })
    .from(offers)
    .innerJoin(sellers, eq(offers.sellerId, sellers.id))
    .where(and(eq(offers.active, true), eq(sellers.status, "active")));
  const matching = rows.filter((r) => offerMatches(r.offer, project));
  if (!matching.length) return [];

  const seen = new Set(
    (
      await ctx.db
        .select({ offerId: offerImpressions.offerId })
        .from(offerImpressions)
        .where(and(eq(offerImpressions.projectId, project.id), inArray(offerImpressions.offerId, matching.map((m) => m.offer.id))))
    ).map((r) => r.offerId),
  );
  // Already-paid offers first (free to show again), then new ones.
  matching.sort((a, b) => Number(seen.has(b.offer.id)) - Number(seen.has(a.offer.id)));

  const shown: { offer: Offer; seller: Seller }[] = [];
  for (const m of matching) {
    if (shown.length >= slots) break;
    if (seen.has(m.offer.id)) {
      shown.push(m);
      continue;
    }
    if (!m.seller.creditAccountId) continue;
    const key = `impression:${m.offer.id}:${project.id}`;
    const [imp] = await ctx.db
      .insert(offerImpressions)
      .values({ id: newId("imp"), offerId: m.offer.id, projectId: project.id })
      .onConflictDoNothing()
      .returning();
    if (!imp) {
      shown.push(m); // a concurrent request already charged it
      continue;
    }
    try {
      const { transactionId } = await ctx.creem.debit(m.seller.creditAccountId, CREDITS_PER_IMPRESSION, `Sponsored delivery to ${project.id}`, key);
      await ctx.db.update(offerImpressions).set({ creemTransactionId: transactionId }).where(eq(offerImpressions.id, imp.id));
      shown.push(m);
    } catch (e) {
      await ctx.db.delete(offerImpressions).where(eq(offerImpressions.id, imp.id));
      if (e instanceof InsufficientCreditsError) {
        await ctx.db.update(sellers).set({ status: "out_of_credits" }).where(eq(sellers.id, m.seller.id));
        continue;
      }
      throw e;
    }
  }
  return shown.map(({ offer, seller }) => ({
    id: offer.id,
    sponsored: true,
    label: "Sponsored",
    sponsor: seller.name,
    url: offer.url,
    title: offer.title,
    image_url: offer.imageUrl,
    price_cents: offer.priceCents,
    currency: offer.currency,
    discount_note: offer.discountNote,
    note: "Paid placement. Not part of the agent's own ranking.",
  }));
}

/**
 * Everything the seller ads dashboard shows: balance, totals, per-offer
 * performance (deliveries and current reach), demand by category, and the
 * CREEM credit ledger.
 */
export async function sellerDashboard(ctx: Ctx, s: Seller) {
  const [view, myOffers, active, demand] = await Promise.all([
    sellerView(ctx, s),
    listOffers(ctx, s),
    ctx.db.select().from(projects).where(eq(projects.status, "active")),
    demandSummary(ctx),
  ]);
  // Only projects whose tier shows ads count as reach (concierge never does).
  const reachable = active.filter((p) => ENTITLEMENTS[maxTier(p.slotTier, p.purchasedTier) ?? "scout"].sponsoredSlots > 0);
  const ids = myOffers.map((o) => o.id);
  const stats = ids.length
    ? await ctx.db
        .select({
          offerId: offerImpressions.offerId,
          deliveries: sql<number>`count(*)::int`,
          last: sql<string | null>`max(${offerImpressions.createdAt})`,
        })
        .from(offerImpressions)
        .where(inArray(offerImpressions.offerId, ids))
        .groupBy(offerImpressions.offerId)
    : [];
  const byOffer = new Map(stats.map((r) => [r.offerId, r]));

  const offersOut = myOffers.map((o) => {
    const st = byOffer.get(o.id);
    const deliveries = st?.deliveries ?? 0;
    return {
      id: o.id,
      title: o.title,
      category: o.category,
      price_cents: o.priceCents,
      currency: o.currency,
      active: o.active,
      deliveries,
      credits_spent: deliveries * CREDITS_PER_IMPRESSION,
      last_delivery_at: st?.last ? new Date(st.last).toISOString() : null,
      // Ad-eligible active projects this offer matches right now (seen or not).
      matching_projects_now: reachable.filter((p) => offerMatches(o, p)).length,
    };
  });

  const totalDeliveries = offersOut.reduce((n, o) => n + o.deliveries, 0);
  const categories = new Map<string, { category: string; offers: number; deliveries: number }>();
  for (const o of offersOut) {
    const key = o.category ?? "uncategorized";
    const c = categories.get(key) ?? { category: key, offers: 0, deliveries: 0 };
    c.offers += 1;
    c.deliveries += o.deliveries;
    categories.set(key, c);
  }

  let ledger: { side: "credit" | "debit"; amount: number; created_at: string; transaction_id: string | null }[] = [];
  let ledgerSource: "creem" | "local" = "creem";
  if (s.creditAccountId) {
    try {
      ledger = (await ctx.creem.listCreditEntries(s.creditAccountId, 50)).map((e) => ({
        side: e.side,
        amount: e.amount,
        created_at: e.createdAt,
        transaction_id: e.transactionId,
      }));
    } catch {
      ledgerSource = "local";
    }
  }
  if (ledgerSource === "local" && ids.length) {
    const rows = await ctx.db
      .select()
      .from(offerImpressions)
      .where(inArray(offerImpressions.offerId, ids))
      .orderBy(desc(offerImpressions.createdAt))
      .limit(50);
    ledger = rows.map((r) => ({
      side: "debit" as const,
      amount: CREDITS_PER_IMPRESSION,
      created_at: r.createdAt.toISOString(),
      transaction_id: r.creemTransactionId,
    }));
  }

  return {
    seller: view,
    totals: {
      deliveries: totalDeliveries,
      credits_spent: totalDeliveries * CREDITS_PER_IMPRESSION,
      active_offers: offersOut.filter((o) => o.active).length,
      reach_now: offersOut.reduce((n, o) => n + (o.active ? o.matching_projects_now : 0), 0),
    },
    offers: offersOut,
    by_category: [...categories.values()],
    demand,
    ledger,
    ledger_source: ledgerSource,
    note: "A delivery = one offer shown to one shopping project (charged once, 1 credit). Concierge projects never see ads.",
  };
}

/** Anonymized demand: how many active projects look for what, and at what budget. */
export async function demandSummary(ctx: Ctx) {
  const rows = await ctx.db
    .select({
      category: projects.category,
      projects: sql<number>`count(*)::int`,
      avg_budget_cents: sql<number | null>`avg((${projects.conditions}->'hard'->>'max_price_cents')::int)::int`,
    })
    .from(projects)
    .where(eq(projects.status, "active"))
    .groupBy(projects.category);
  return rows.filter((r) => r.category);
}
