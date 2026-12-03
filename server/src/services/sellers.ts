import { and, desc, eq, inArray, sql } from "drizzle-orm";
import { InsufficientCreditsError } from "../billing/creem";
import { offerImpressions, offers, projects, sellers, type Offer, type Project, type Seller } from "../db/schema";
import { activePass, ENTITLEMENTS, maxTier } from "../domain/entitlements";
import { ApiError, badRequest, notFound } from "../domain/errors";
import { newId } from "../domain/ids";
import { evaluateAd, type AdMatch } from "../domain/ad-matching";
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
  input: {
    title: string;
    url: string;
    price_cents: number;
    currency?: string;
    image_url?: string;
    category?: string;
    keywords?: string[];
    attributes?: Record<string, unknown>;
    discount_note?: string;
  },
) {
  if (!input.title || !input.url || !Number.isInteger(input.price_cents) || input.price_cents <= 0)
    throw badRequest("title, url and positive integer price_cents are required");
  try {
    new URL(input.url);
  } catch {
    throw badRequest("url must be an absolute URL");
  }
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
      attributes: input.attributes ?? {},
      discountNote: input.discount_note ?? null,
    })
    .returning();
  return o;
}

export async function listOffers(ctx: Ctx, seller: Seller) {
  return ctx.db.select().from(offers).where(eq(offers.sellerId, seller.id)).orderBy(desc(offers.createdAt));
}

export async function updateOffer(
  ctx: Ctx,
  seller: Seller,
  offerId: string,
  patch: { active?: boolean; price_cents?: number; discount_note?: string; attributes?: Record<string, unknown> },
) {
  if (patch.price_cents !== undefined && (!Number.isInteger(patch.price_cents) || patch.price_cents <= 0)) throw badRequest("price_cents must be a positive integer");
  const [o] = await ctx.db
    .update(offers)
    .set({
      ...(patch.active !== undefined && { active: patch.active }),
      ...(patch.price_cents !== undefined && { priceCents: patch.price_cents }),
      ...(patch.discount_note !== undefined && { discountNote: patch.discount_note }),
      ...(patch.attributes !== undefined && { attributes: patch.attributes, verificationStatus: "unverified" as const, verifiedAt: null }),
    })
    .where(and(eq(offers.id, offerId), eq(offers.sellerId, seller.id)))
    .returning();
  if (!o) throw notFound("Offer");
  return o;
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
  const matching = rows
    .map((row) => ({ ...row, match: evaluateAd(row.offer, row.seller, project) }))
    .filter((row) => row.match.eligible);
  if (!matching.length) return [];

  const seen = new Set(
    (
      await ctx.db
        .select({ offerId: offerImpressions.offerId })
        .from(offerImpressions)
        .where(and(eq(offerImpressions.projectId, project.id), inArray(offerImpressions.offerId, matching.map((m) => m.offer.id))))
    ).map((r) => r.offerId),
  );
  const impressionRows = await ctx.db
    .select({ offerId: offerImpressions.offerId, deliveries: sql<number>`count(*)::int` })
    .from(offerImpressions)
    .where(inArray(offerImpressions.offerId, matching.map((m) => m.offer.id)))
    .groupBy(offerImpressions.offerId);
  const deliveryCount = new Map(impressionRows.map((row) => [row.offerId, row.deliveries]));
  // Preference fit dominates; a small delivery-count penalty gives equally relevant sellers a fair rotation.
  matching.sort((a, b) => {
    const aScore = a.match.score - Math.min(0.15, (deliveryCount.get(a.offer.id) ?? 0) * 0.01);
    const bScore = b.match.score - Math.min(0.15, (deliveryCount.get(b.offer.id) ?? 0) * 0.01);
    return bScore - aScore || a.offer.createdAt.getTime() - b.offer.createdAt.getTime();
  });

  const shown: { offer: Offer; seller: Seller; match: AdMatch }[] = [];
  const shownSellers = new Set<string>();
  for (const m of matching) {
    if (shown.length >= slots) break;
    if (shownSellers.has(m.seller.id)) continue;
    if (seen.has(m.offer.id)) {
      shown.push(m);
      shownSellers.add(m.seller.id);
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
      shownSellers.add(m.seller.id);
      continue;
    }
    try {
      const { transactionId } = await ctx.creem.debit(m.seller.creditAccountId, CREDITS_PER_IMPRESSION, `Sponsored delivery to ${project.id}`, key);
      await ctx.db.update(offerImpressions).set({ creemTransactionId: transactionId }).where(eq(offerImpressions.id, imp.id));
      shown.push(m);
      shownSellers.add(m.seller.id);
    } catch (e) {
      await ctx.db.delete(offerImpressions).where(eq(offerImpressions.id, imp.id));
      if (e instanceof InsufficientCreditsError) {
        await ctx.db.update(sellers).set({ status: "out_of_credits" }).where(eq(sellers.id, m.seller.id));
        continue;
      }
      throw e;
    }
  }
  return shown.map(({ offer, seller, match }) => ({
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
    match_score: match.score,
    matched: match.matched,
    not_matched: match.notMatched,
    violated: match.violated,
    reason: match.reason,
    verification: {
      status: offer.verificationStatus,
      verified_at: offer.verifiedAt,
      source_url: offer.verificationSourceUrl,
    },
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
  const reachable = active.filter((p) => ENTITLEMENTS[maxTier(p.slotTier, activePass(p)) ?? "scout"].sponsoredSlots > 0);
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
      matching_projects_now: reachable.filter((p) => evaluateAd(o, s, p).eligible).length,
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
