import type { Conditions, Offer, Project, Seller } from "../db/schema";

type Preference = { values: unknown[]; weight: number };

export type AdMatch = {
  eligible: boolean;
  score: number;
  matched: string[];
  notMatched: string[];
  violated: string[];
  reason: string;
};

const norm = (value: unknown) => (typeof value === "string" ? value.trim().toLowerCase() : value);
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [value]);

function preference(value: unknown): Preference {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const obj = value as Record<string, unknown>;
    const raw = obj.values ?? obj.value;
    if (raw !== undefined) return { values: list(raw), weight: typeof obj.weight === "number" ? Math.max(0, obj.weight) : 1 };
  }
  return { values: list(value), weight: 1 };
}

function intersects(actual: unknown, wanted: unknown[]) {
  const actuals = list(actual).map(norm);
  return wanted.map(norm).some((v) => actuals.includes(v));
}

function productFacts(offer: Offer) {
  return {
    ...offer.attributes,
    category: offer.category,
    price_cents: offer.verifiedPriceCents ?? offer.priceCents,
    max_price_cents: offer.verifiedPriceCents ?? offer.priceCents,
  } as Record<string, unknown>;
}

const aliases: Record<string, string[]> = {
  ship_to: ["ship_to", "ships_to"],
  ships_to: ["ships_to", "ship_to"],
  delivery_by: ["delivery_by", "estimated_delivery_date"],
};

function fact(facts: Record<string, unknown>, key: string) {
  for (const candidate of aliases[key] ?? [key]) if (facts[candidate] !== undefined) return facts[candidate];
  return undefined;
}

function hardSatisfied(key: string, wanted: unknown, facts: Record<string, unknown>) {
  const actual = fact(facts, key);
  if (key === "max_price_cents" && typeof wanted === "number") return typeof facts.price_cents === "number" && facts.price_cents <= wanted;
  if (key.startsWith("min_") && typeof wanted === "number") {
    const candidate = facts[key.slice(4)] ?? actual;
    return typeof candidate === "number" && candidate >= wanted;
  }
  if (key === "adult" && wanted === true) return facts.kids !== true;
  if (actual === undefined || actual === null) return false;
  return intersects(actual, preference(wanted).values);
}

function avoided(avoid: unknown[] | undefined, facts: Record<string, unknown>) {
  if (!avoid) return [];
  const hits: string[] = [];
  for (const rule of avoid) {
    if (typeof rule === "string" && facts[rule]) hits.push(rule);
    else if (rule && typeof rule === "object") {
      for (const [key, value] of Object.entries(rule as Record<string, unknown>)) {
        if (facts[key] !== undefined && intersects(facts[key], list(value))) hits.push(key);
      }
    }
  }
  return hits;
}

export function evaluateAd(offer: Offer, seller: Seller, project: Project): AdMatch {
  const conditions: Conditions = project.conditions;
  const prefs = conditions.ad_preferences ?? {};
  const facts = productFacts(offer);
  const violated: string[] = [];
  const matched: string[] = [];
  const notMatched: string[] = [];

  if (prefs.enabled === false) violated.push("ads_disabled");
  if (project.category && offer.category !== project.category.toLowerCase()) violated.push("category");
  if ((prefs.blocked_sellers ?? []).map(norm).includes(norm(seller.id)) || (prefs.blocked_sellers ?? []).map(norm).includes(norm(seller.name)))
    violated.push("blocked_seller");
  if (prefs.only_verified && offer.verificationStatus !== "verified") violated.push("not_verified");
  if (prefs.only_verified_discounts && (offer.verificationStatus !== "verified" || !offer.discountNote)) violated.push("discount_not_verified");
  for (const key of prefs.blocked_attributes ?? []) if (facts[key]) violated.push(`blocked:${key}`);

  for (const [key, wanted] of Object.entries(conditions.hard ?? {})) {
    if (hardSatisfied(key, wanted, facts)) matched.push(key);
    else violated.push(key);
  }
  for (const key of avoided(conditions.avoid, facts)) violated.push(`avoid:${key}`);
  if (violated.length) return { eligible: false, score: 0, matched, notMatched, violated, reason: `Excluded: ${violated.join(", ")}` };

  let earned = 0;
  let possible = 0;
  for (const [key, raw] of Object.entries(conditions.soft ?? {})) {
    const pref = preference(raw);
    possible += pref.weight;
    const actual = fact(facts, key);
    if (actual !== undefined && intersects(actual, pref.values)) {
      earned += pref.weight;
      matched.push(key);
    } else notMatched.push(key);
  }

  const priority = Array.isArray(conditions.intent?.priority) ? conditions.intent.priority.filter((v): v is string => typeof v === "string") : [];
  let intentEarned = 0;
  for (const key of priority) {
    if (fact(facts, key) !== undefined) {
      intentEarned += 1;
      if (!matched.includes(key)) matched.push(key);
    } else if (!notMatched.includes(key)) notMatched.push(key);
  }
  const preferenceScore = possible ? earned / possible : 1;
  const intentScore = priority.length ? intentEarned / priority.length : 1;
  const verificationScore = offer.verificationStatus === "verified" ? 1 : 0.5;
  const score = Number((0.6 * preferenceScore + 0.25 * intentScore + 0.15 * verificationScore).toFixed(3));
  const reason = matched.length
    ? `Matches ${matched.join(", ")}${notMatched.length ? `; does not match ${notMatched.join(", ")}` : ""}.`
    : "Matches all required conditions.";
  return { eligible: true, score, matched, notMatched, violated, reason };
}
