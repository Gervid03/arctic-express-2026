/**
 * Single source of truth for project tiers, human plans and prices.
 * Read by the API, MCP, the shopping agent (budgets) and the tracker (intervals).
 * Numbers are hypotheses until Part 1 measures real Keenable costs.
 *
 * Two separate ideas:
 * - A project TIER (scout / hunter / concierge) is what one project can do.
 * - A human PLAN (free / plus / pro) is how many projects of each tier can be open at once ("slots").
 * Agents without slots buy a tier for a single project with wallet credits.
 */

export const TIERS = ["scout", "hunter", "concierge"] as const;
export type Tier = (typeof TIERS)[number];

export const PLANS = ["free", "plus", "pro"] as const;
export type Plan = (typeof PLANS)[number];

export interface TierEntitlements {
  /** Max candidates kept per project. */
  maxCandidates: number;
  /** Max Keenable calls the agent may make per chat turn. */
  searchBudget: number;
  /** Max chat messages per project (null = unlimited). */
  chatMessages: number | null;
  /** Days of price history (Time Machine). 0 = locked. */
  priceHistoryDays: number;
  /** Price tracking; null = locked. */
  tracking: { intervalHours: number; days: number; maxTracked: number } | null;
  /** Agent callbacks (webhooks to the caller) on price events. */
  callbacks: boolean;
  /** Sponsored seller offers shown among candidates. */
  sponsoredSlots: number;
}

export const ENTITLEMENTS: Record<Tier, TierEntitlements> = {
  scout: {
    maxCandidates: 10,
    searchBudget: 20,
    chatMessages: 15,
    priceHistoryDays: 0,
    tracking: null,
    callbacks: false,
    sponsoredSlots: 2,
  },
  hunter: {
    maxCandidates: 30,
    searchBudget: 60,
    chatMessages: 100,
    priceHistoryDays: 90,
    // 14 checks × 5 items = 70 page reads per project, worst case.
    tracking: { intervalHours: 24, days: 14, maxTracked: 5 },
    callbacks: true,
    sponsoredSlots: 1,
  },
  concierge: {
    maxCandidates: 100,
    searchBudget: 200,
    chatMessages: null,
    priceHistoryDays: 365,
    // 120 checks × 10 items = 1,200 page reads per project, worst case.
    tracking: { intervalHours: 12, days: 60, maxTracked: 10 },
    callbacks: true,
    sponsoredSlots: 0,
  },
};

/** Slots per tier. null = unlimited, 0 = none. */
export type Slots = Record<Tier, number | null>;

export interface PlanInfo {
  name: string;
  slots: Slots;
  priceCents: number;
  productKey: "plan_plus_monthly" | "plan_pro_monthly" | null;
  /** Free trial on the first subscription only. */
  trialDays: number;
}

export const PLAN_INFO: Record<Plan, PlanInfo> = {
  free: { name: "Basic", slots: { scout: 3, hunter: 0, concierge: 0 }, priceCents: 0, productKey: null, trialDays: 0 },
  plus: { name: "Plus", slots: { scout: null, hunter: 3, concierge: 0 }, priceCents: 299, productKey: "plan_plus_monthly", trialDays: 7 },
  pro: { name: "Pro", slots: { scout: null, hunter: 10, concierge: 3 }, priceCents: 799, productKey: "plan_pro_monthly", trialDays: 0 },
};

/** Wallet price (credits) to unlock a tier for one project. 1 credit = €0.10. */
/**
 * 30-day pass prices in credits (1 credit = €0.10). Sized from Keenable costs ($4 per 1,000 searches or
 * pages, Monitors free): a typical scout project is ~45 requests (≈ €0.17), hunter ~200 (≈ €0.75),
 * concierge ~600 (≈ €2.20), with tracking on Keenable Monitors.
 */
export const TIER_CREDIT_PRICE: Record<Tier, number> = { scout: 5, hunter: 20, concierge: 50 };
/** Card payments cost 3.9% + ~€0.37 at CREEM, so passes below this are sold for wallet credits only. */
export const MIN_CARD_PASS_CENTS = 200;
export const CREDIT_VALUE_CENTS = 10;

export const tierRank = (t: Tier | null | undefined) => (t ? TIERS.indexOf(t) + 1 : 0);
export const maxTier = (...ts: (Tier | null | undefined)[]): Tier | null =>
  ts.reduce<Tier | null>((best, t) => (tierRank(t) > tierRank(best) ? (t as Tier) : best), null);

/** Cheapest tier that satisfies a predicate. */
export function minTierFor(pred: (e: TierEntitlements) => boolean): Tier | null {
  return TIERS.find((t) => pred(ENTITLEMENTS[t])) ?? null;
}

/** Credits to go from what was already bought for this project to `target`. */
/** A project pass is a one-time purchase of a tier for one project, for a fixed term. */
export const PASS_TERMS = [30, 90] as const;
export type PassTerm = (typeof PASS_TERMS)[number];
export const isPassTerm = (n: unknown): n is PassTerm => PASS_TERMS.includes(n as PassTerm);

/** Wallet price of a pass. 90 days costs 2× the 30-day price (search costs come up front). */
export function passPriceCredits(tier: Tier, term: PassTerm): number {
  return term === 30 ? TIER_CREDIT_PRICE[tier] : TIER_CREDIT_PRICE[tier] * 2;
}

/**
 * Cost of moving a project to `target` for `term` days with wallet credits.
 * An upgrade during an active pass is charged the difference (and starts a new term);
 * the same tier again extends the pass at full price.
 */
export function upgradeCost(activePass: Tier | null, target: Tier, term: PassTerm = 30): number {
  const credit = activePass && activePass !== target ? passPriceCredits(activePass, term) : 0;
  return Math.max(0, passPriceCredits(target, term) - credit);
}

/** The purchased tier if its pass has not run out. */
export function activePass(p: { purchasedTier: Tier | null; purchasedUntil?: Date | null }, now = new Date()): Tier | null {
  if (!p.purchasedTier) return null;
  if (p.purchasedUntil && p.purchasedUntil <= now) return null;
  return p.purchasedTier;
}

/**
 * Whether a set of slot-assigned projects fits a plan. A higher slot can host a
 * lower-tier project, so for each level k: projects at tier ≥ k ≤ slots at tier ≥ k.
 */
export function fitsSlots(slots: Slots, assigned: Tier[]): boolean {
  for (let k = 0; k < TIERS.length; k++) {
    const higher = TIERS.slice(k);
    const capacity = higher.reduce<number | null>((sum, t) => (sum === null || slots[t] === null ? null : sum + (slots[t] as number)), 0);
    if (capacity === null) continue;
    const used = assigned.filter((t) => higher.includes(t)).length;
    if (used > capacity) return false;
  }
  return true;
}

/** Remaining slots per tier given what is in use (accounts for higher slots hosting lower tiers). */
export function freeSlots(slots: Slots, assigned: Tier[]): Record<Tier, number | null> {
  const out = {} as Record<Tier, number | null>;
  for (const t of TIERS) {
    const hosts = TIERS.slice(TIERS.indexOf(t));
    // Unlimited if any slot type that can host this tier is unlimited.
    if (hosts.some((x) => slots[x] === null)) {
      out[t] = null;
      continue;
    }
    const max = hosts.reduce((s, x) => s + (slots[x] as number), 0);
    let n = 0;
    while (n < max && fitsSlots(slots, [...assigned, ...Array<Tier>(n + 1).fill(t)])) n++;
    out[t] = n;
  }
  return out;
}

/** Machine-readable pricing, served at GET /api/pricing. */
export function pricingDocument() {
  return {
    currency: "EUR",
    credit_value_cents: CREDIT_VALUE_CENTS,
    tiers: TIERS.map((t) => ({
      tier: t,
      wallet_price_credits: TIER_CREDIT_PRICE[t],
      passes: PASS_TERMS.map((d) => ({
        term_days: d,
        credits: passPriceCredits(t, d),
        price_cents: passPriceCredits(t, d) * CREDIT_VALUE_CENTS,
        product: `project_${t}_${d}d`,
      })),
      entitlements: ENTITLEMENTS[t],
    })),
    wallet: { product: "wallet_credits_100", price_cents_per_100: 100 * CREDIT_VALUE_CENTS, buy_in_multiples_of: 100 },
    plans: PLANS.map((p) => ({
      plan: p,
      name: PLAN_INFO[p].name,
      price_cents_per_month: PLAN_INFO[p].priceCents,
      slots: PLAN_INFO[p].slots,
      product: PLAN_INFO[p].productKey,
      trial_days: PLAN_INFO[p].trialDays,
    })),
    how_to_pay: {
      humans:
        "Subscribe to a plan (POST /api/billing/checkout with product plan_plus_monthly or plan_pro_monthly). A plan gives slots: how many projects of each tier can be open at once. A higher slot can host a lower tier. Archiving a project frees its slot. Plus starts with a 7-day free trial on the first subscription.",
      agents:
        "Agents use their human's slots. Without a free slot, buy a project pass (a tier for one project, 30 or 90 days) with wallet credits (POST /api/projects/{id}/purchase {tier, term_days}) or by card (POST /api/projects/{id}/checkout). A human tops up the wallet once (product wallet_credits_200) and sets a per-project spend limit.",
      effective_tier: "max(slot tier, tier bought with credits)",
      slot_values: "null = unlimited",
    },
  };
}
