import {
  boolean,
  index,
  integer,
  jsonb,
  pgTable,
  real,
  serial,
  text,
  timestamp,
  uniqueIndex,
} from "drizzle-orm/pg-core";

const createdAt = () => timestamp("created_at", { withTimezone: true }).notNull().defaultNow();
const ts = (name: string) => timestamp(name, { withTimezone: true });

/**
 * One customer. Either a human (signed in) or an agent that registered itself
 * and has not been claimed by a human yet.
 */
export const accounts = pgTable("accounts", {
  id: text("id").primaryKey(),
  kind: text("kind").$type<"human" | "agent">().notNull(),
  email: text("email").unique(),
  name: text("name"),
  plan: text("plan").$type<"free" | "plus" | "pro">().notNull().default("free"),
  planStatus: text("plan_status"),
  planPeriodEnd: ts("plan_period_end"),
  creemCustomerId: text("creem_customer_id"),
  creemSubscriptionId: text("creem_subscription_id"),
  walletAccountId: text("wallet_account_id"),
  /** Max wallet credits an agent may spend on a single project. Only humans can change it. */
  agentSpendLimitPerProject: integer("agent_spend_limit_per_project").notNull().default(200),
  claimTokenHash: text("claim_token_hash"),
  claimedAt: ts("claimed_at"),
  createdAt: createdAt(),
});

export const apiKeys = pgTable("api_keys", {
  id: text("id").primaryKey(),
  accountId: text("account_id").notNull().references(() => accounts.id, { onDelete: "cascade" }),
  keyHash: text("key_hash").notNull().unique(),
  prefix: text("prefix").notNull(),
  /** Who acts with this key. Shown in the activity log. */
  actor: text("actor").$type<"human" | "agent">().notNull(),
  label: text("label"),
  lastUsedAt: ts("last_used_at"),
  revokedAt: ts("revoked_at"),
  createdAt: createdAt(),
});

export type Conditions = {
  /** Must hold, or the candidate is dropped. e.g. max_price_cents, gender, size, ship_to */
  hard: Record<string, unknown>;
  /** Nice to have; affects ranking only. e.g. color, waterproof */
  soft: Record<string, unknown>;
  /** Purchase context and priorities inferred by the agent, e.g. deadline, priority, risk_tolerance. */
  intent?: Record<string, unknown>;
  /** Product traits or sellers the shopper explicitly wants excluded. */
  avoid?: unknown[];
  /** Per-project controls for paid placements. */
  ad_preferences?: {
    enabled?: boolean;
    only_verified?: boolean;
    only_verified_discounts?: boolean;
    blocked_sellers?: string[];
    blocked_attributes?: string[];
  };
};

export const projects = pgTable(
  "projects",
  {
    id: text("id").primaryKey(),
    accountId: text("account_id").notNull().references(() => accounts.id, { onDelete: "cascade" }),
    title: text("title").notNull(),
    request: text("request"),
    category: text("category"),
    conditions: jsonb("conditions").$type<Conditions>().notNull().default({ hard: {}, soft: {} }),
    /** Tier this project runs at using one of the owner's plan slots (null = no slot). */
    slotTier: text("slot_tier").$type<"scout" | "hunter" | "concierge">(),
    /** Tier bought for this project with wallet credits (independent of the plan). */
    purchasedTier: text("purchased_tier").$type<"scout" | "hunter" | "concierge">(),
    /** End of the project pass. After it the project falls back to its slot tier. */
    purchasedUntil: ts("purchased_until"),
    status: text("status").$type<"active" | "archived">().notNull().default("active"),
    createdAt: createdAt(),
    updatedAt: ts("updated_at").notNull().defaultNow(),
  },
  (t) => [index("projects_account_idx").on(t.accountId)],
);

export const messages = pgTable(
  "messages",
  {
    id: text("id").primaryKey(),
    projectId: text("project_id").notNull().references(() => projects.id, { onDelete: "cascade" }),
    role: text("role").$type<"user" | "assistant">().notNull(),
    actor: text("actor").$type<"human" | "agent" | "system">().notNull(),
    content: text("content").notNull(),
    data: jsonb("data"),
    createdAt: createdAt(),
  },
  (t) => [index("messages_project_idx").on(t.projectId)],
);

export const candidates = pgTable(
  "candidates",
  {
    id: text("id").primaryKey(),
    projectId: text("project_id").notNull().references(() => projects.id, { onDelete: "cascade" }),
    url: text("url").notNull(),
    site: text("site"),
    title: text("title").notNull(),
    brand: text("brand"),
    imageUrl: text("image_url"),
    priceCents: integer("price_cents"),
    currency: text("currency"),
    attributes: jsonb("attributes").$type<Record<string, unknown>>().notNull().default({}),
    score: real("score"),
    reason: text("reason"),
    matched: jsonb("matched").$type<string[]>().notNull().default([]),
    violated: jsonb("violated").$type<string[]>().notNull().default([]),
    status: text("status").$type<"active" | "rejected">().notNull().default("active"),
    sourceUrl: text("source_url"),
    capturedAt: ts("captured_at"),
    createdAt: createdAt(),
  },
  (t) => [
    index("candidates_project_idx").on(t.projectId),
    uniqueIndex("candidates_project_url_uq").on(t.projectId, t.url),
  ],
);

export const priceSnapshots = pgTable(
  "price_snapshots",
  {
    id: serial("id").primaryKey(),
    candidateId: text("candidate_id").notNull().references(() => candidates.id, { onDelete: "cascade" }),
    priceCents: integer("price_cents").notNull(),
    currency: text("currency").notNull(),
    capturedAt: ts("captured_at").notNull(),
    source: text("source").$type<"live" | "time_machine" | "agent">().notNull(),
    sourceUrl: text("source_url"),
  },
  (t) => [index("snapshots_candidate_idx").on(t.candidateId, t.capturedAt)],
);

export const trackings = pgTable("trackings", {
  id: text("id").primaryKey(),
  candidateId: text("candidate_id").notNull().unique().references(() => candidates.id, { onDelete: "cascade" }),
  projectId: text("project_id").notNull().references(() => projects.id, { onDelete: "cascade" }),
  intervalHours: integer("interval_hours").notNull(),
  until: ts("until").notNull(),
  targetPriceCents: integer("target_price_cents"),
  callbackUrl: text("callback_url"),
  callbackSecret: text("callback_secret"),
  active: boolean("active").notNull().default(true),
  lastCheckedAt: ts("last_checked_at"),
  createdAt: createdAt(),
});

export const notifications = pgTable(
  "notifications",
  {
    id: text("id").primaryKey(),
    accountId: text("account_id").notNull().references(() => accounts.id, { onDelete: "cascade" }),
    projectId: text("project_id").references(() => projects.id, { onDelete: "cascade" }),
    candidateId: text("candidate_id"),
    type: text("type").notNull(),
    message: text("message").notNull(),
    data: jsonb("data"),
    readAt: ts("read_at"),
    createdAt: createdAt(),
  },
  (t) => [index("notifications_account_idx").on(t.accountId)],
);

/** Who did what, human or agent. Powers the "agent parity" activity feed. */
export const activities = pgTable(
  "activities",
  {
    id: text("id").primaryKey(),
    accountId: text("account_id").notNull().references(() => accounts.id, { onDelete: "cascade" }),
    projectId: text("project_id").references(() => projects.id, { onDelete: "cascade" }),
    actor: text("actor").$type<"human" | "agent" | "system">().notNull(),
    type: text("type").notNull(),
    summary: text("summary").notNull(),
    data: jsonb("data"),
    createdAt: createdAt(),
  },
  (t) => [index("activities_project_idx").on(t.projectId)],
);

export const payments = pgTable("payments", {
  id: text("id").primaryKey(),
  accountId: text("account_id").references(() => accounts.id, { onDelete: "set null" }),
  sellerId: text("seller_id"),
  productKey: text("product_key").notNull(),
  creemCheckoutId: text("creem_checkout_id").unique(),
  status: text("status").$type<"pending" | "completed">().notNull().default("pending"),
  amountCents: integer("amount_cents"),
  currency: text("currency"),
  createdAt: createdAt(),
  completedAt: ts("completed_at"),
});

export const webhookEvents = pgTable("webhook_events", {
  id: text("id").primaryKey(),
  type: text("type").notNull(),
  receivedAt: ts("received_at").notNull().defaultNow(),
  processedAt: ts("processed_at"),
  error: text("error"),
});

export const walletSpend = pgTable("wallet_spend", {
  id: text("id").primaryKey(),
  accountId: text("account_id").notNull().references(() => accounts.id, { onDelete: "cascade" }),
  projectId: text("project_id").references(() => projects.id, { onDelete: "set null" }),
  amount: integer("amount").notNull(),
  reason: text("reason").notNull(),
  idempotencyKey: text("idempotency_key").notNull().unique(),
  creemTransactionId: text("creem_transaction_id"),
  actor: text("actor").$type<"human" | "agent">().notNull(),
  createdAt: createdAt(),
});

export const sellers = pgTable("sellers", {
  id: text("id").primaryKey(),
  accountId: text("account_id").notNull().unique().references(() => accounts.id, { onDelete: "cascade" }),
  name: text("name").notNull(),
  website: text("website"),
  creemCustomerId: text("creem_customer_id"),
  creditAccountId: text("credit_account_id"),
  status: text("status").$type<"active" | "out_of_credits">().notNull().default("active"),
  createdAt: createdAt(),
});

export const offers = pgTable("offers", {
  id: text("id").primaryKey(),
  sellerId: text("seller_id").notNull().references(() => sellers.id, { onDelete: "cascade" }),
  title: text("title").notNull(),
  url: text("url").notNull(),
  imageUrl: text("image_url"),
  priceCents: integer("price_cents").notNull(),
  currency: text("currency").notNull().default("EUR"),
  category: text("category"),
  keywords: jsonb("keywords").$type<string[]>().notNull().default([]),
  /** Objective product facts. Sellers describe products; they do not choose user traits to target. */
  attributes: jsonb("attributes").$type<Record<string, unknown>>().notNull().default({}),
  discountNote: text("discount_note"),
  verificationStatus: text("verification_status").$type<"unverified" | "verified" | "rejected" | "stale">().notNull().default("unverified"),
  verifiedAt: ts("verified_at"),
  verifiedPriceCents: integer("verified_price_cents"),
  verificationSourceUrl: text("verification_source_url"),
  active: boolean("active").notNull().default(true),
  createdAt: createdAt(),
});

export const offerImpressions = pgTable(
  "offer_impressions",
  {
    id: text("id").primaryKey(),
    offerId: text("offer_id").notNull().references(() => offers.id, { onDelete: "cascade" }),
    projectId: text("project_id").notNull().references(() => projects.id, { onDelete: "cascade" }),
    creemTransactionId: text("creem_transaction_id"),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("impressions_offer_project_uq").on(t.offerId, t.projectId)],
);

/**
 * Short, human-friendly links (/c/:code) that redirect to a CREEM checkout.
 * Agents hand these to their humans in chat, SMS or voice; clicks are counted.
 */
export const shortLinks = pgTable(
  "short_links",
  {
    code: text("code").primaryKey(),
    targetUrl: text("target_url").notNull(),
    accountId: text("account_id").references(() => accounts.id, { onDelete: "cascade" }),
    paymentId: text("payment_id").references(() => payments.id, { onDelete: "cascade" }),
    createdBy: text("created_by").$type<"human" | "agent" | "system">().notNull().default("system"),
    clicks: integer("clicks").notNull().default(0),
    lastClickedAt: ts("last_clicked_at"),
    expiresAt: ts("expires_at"),
    createdAt: createdAt(),
  },
  (t) => [index("short_links_payment_idx").on(t.paymentId)],
);

export type ShortLink = typeof shortLinks.$inferSelect;
export type Account = typeof accounts.$inferSelect;
export type ApiKey = typeof apiKeys.$inferSelect;
export type Project = typeof projects.$inferSelect;
export type Candidate = typeof candidates.$inferSelect;
export type Seller = typeof sellers.$inferSelect;
export type Offer = typeof offers.$inferSelect;
export type Tracking = typeof trackings.$inferSelect;
