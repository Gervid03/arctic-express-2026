import { existsSync, readFileSync } from "node:fs";
import { CREDIT_VALUE_CENTS, ENTITLEMENTS, PASS_TERMS, passPriceCredits, TIERS, type PassTerm, type Plan, type Tier } from "../domain/entitlements";

export type PassProductKey = `project_${Tier}_${PassTerm}d`;
export type ProductKey = "plan_plus_monthly" | "plan_pro_monthly" | "wallet_credits_100" | "seller_credits_100" | PassProductKey;
export const passProductKey = (tier: Tier, term: PassTerm) => `project_${tier}_${term}d` as PassProductKey;

export interface ProductSpec {
  key: ProductKey;
  name: string;
  description: string;
  priceCents: number;
  currency: "EUR";
  billingType: "recurring" | "onetime";
  billingPeriod: "every-month" | "once";
  grants: { plan?: Plan; walletCredits?: number; sellerCredits?: number; projectPass?: { tier: Tier; days: PassTerm } };
}

const TIER_BLURB: Record<Tier, string> = {
  scout: `up to ${ENTITLEMENTS.scout.maxCandidates} candidates and the research chat`,
  hunter: "price history, tracking and price-drop alerts",
  concierge: "1-year price history, tracking twice a day, no sponsored offers",
};

const passProducts = Object.fromEntries(
  TIERS.flatMap((tier) =>
    PASS_TERMS.map((days) => {
      const key = passProductKey(tier, days);
      const spec: ProductSpec = {
        key,
        name: `${tier[0].toUpperCase()}${tier.slice(1)} project, ${days} days`,
        description: `One shopping project at ${tier} level for ${days} days: ${TIER_BLURB[tier]}. One-time payment.`,
        priceCents: passPriceCredits(tier, days) * CREDIT_VALUE_CENTS,
        currency: "EUR",
        billingType: "onetime",
        billingPeriod: "once",
        grants: { projectPass: { tier, days } },
      };
      return [key, spec];
    }),
  ),
) as Record<PassProductKey, ProductSpec>;

/** The CREEM products. `npm run creem:setup` creates them and writes their ids to creem.products.json. */
export const CATALOG: Record<ProductKey, ProductSpec> = {
  plan_plus_monthly: {
    key: "plan_plus_monthly",
    name: "Plus plan",
    description: "Unlimited scout projects and 3 hunter projects at once: price history, tracking and price-drop alerts.",
    priceCents: 499,
    currency: "EUR",
    billingType: "recurring",
    billingPeriod: "every-month",
    grants: { plan: "plus" },
  },
  plan_pro_monthly: {
    key: "plan_pro_monthly",
    name: "Pro plan",
    description: "Unlimited scout, 10 hunter and 3 concierge projects at once. Concierge: 1-year price history, tracking twice a day, no sponsored offers.",
    priceCents: 1299,
    currency: "EUR",
    billingType: "recurring",
    billingPeriod: "every-month",
    grants: { plan: "pro" },
  },
  wallet_credits_100: {
    key: "wallet_credits_100",
    name: "Wallet credits ×100",
    description: "100 credits to buy project passes (hunter 30 days = 30 credits). Buy any multiple of 100.",
    priceCents: 1000,
    currency: "EUR",
    billingType: "onetime",
    billingPeriod: "once",
    grants: { walletCredits: 100 },
  },
  seller_credits_100: {
    key: "seller_credits_100",
    name: "Seller offer credits ×100",
    description: "100 sponsored-offer deliveries to shoppers whose projects match your offer.",
    priceCents: 1000,
    currency: "EUR",
    billingType: "onetime",
    billingPeriod: "once",
    grants: { sellerCredits: 100 },
  },
  ...passProducts,
};

export type ProductIds = Partial<Record<ProductKey, string>>;

export class Catalog {
  constructor(private ids: ProductIds) {}

  static fromFile(file: string): Catalog {
    if (!existsSync(file)) return new Catalog({});
    return new Catalog(JSON.parse(readFileSync(file, "utf8")).products ?? {});
  }

  /** CREEM product id for a key. Fake mode uses the key itself as the id. */
  productId(key: ProductKey, fake: boolean): string {
    const id = this.ids[key];
    if (id) return id;
    if (fake) return `prod_fake_${key}`;
    throw new Error(`CREEM product id for ${key} is missing. Run \`npm run creem:setup\`.`);
  }

  keyForProductId(productId: string | undefined | null): ProductKey | null {
    if (!productId) return null;
    const hit = (Object.entries(this.ids) as [ProductKey, string][]).find(([, id]) => id === productId);
    if (hit) return hit[0];
    const fake = productId.replace(/^prod_fake_/, "");
    return fake in CATALOG ? (fake as ProductKey) : null;
  }
}
