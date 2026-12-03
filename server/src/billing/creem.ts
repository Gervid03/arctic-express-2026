import { createHmac, timingSafeEqual } from "node:crypto";
import { newId } from "../domain/ids";

/** Thrown when a debit would take a credit account below zero. */
export class InsufficientCreditsError extends Error {
  constructor(public accountId: string) {
    super("insufficient_balance");
  }
}

export class CreemApiError extends Error {
  constructor(public status: number, public body: unknown) {
    super(`CREEM API error ${status}: ${JSON.stringify(body)}`);
  }
}

export interface CheckoutRequest {
  productId: string;
  requestId: string;
  metadata: Record<string, string>;
  successUrl: string;
  customerEmail?: string;
  units?: number;
  /** Free trial for a subscription product (CREEM `trial_period_days`). */
  trialPeriodDays?: number;
}

/** One line of a CREEM customer-credits ledger. */
export interface CreditEntry {
  id: string;
  transactionId: string | null;
  side: "credit" | "debit";
  amount: number;
  createdAt: string;
}

/** The subset of the CREEM API this server uses. */
export interface CreemGateway {
  readonly mode: "fake" | "live";
  createCheckout(req: CheckoutRequest): Promise<{ id: string; checkoutUrl: string }>;
  /** The checkout object (same shape as the checkout.completed webhook object). */
  getCheckout(checkoutId: string): Promise<Record<string, any>>;
  upgradeSubscription(subscriptionId: string, productId: string): Promise<void>;
  cancelSubscription(subscriptionId: string): Promise<void>;
  findCreditAccount(customerId: string, name: string): Promise<{ id: string } | null>;
  createCreditAccount(customerId: string, name: string, unitLabel: string): Promise<{ id: string }>;
  credit(accountId: string, amount: number, reference: string, idempotencyKey: string): Promise<{ transactionId: string }>;
  /** @throws InsufficientCreditsError */
  debit(accountId: string, amount: number, reference: string, idempotencyKey: string): Promise<{ transactionId: string }>;
  getBalance(accountId: string): Promise<number>;
  /** Newest first. */
  listCreditEntries(accountId: string, limit: number): Promise<CreditEntry[]>;
  /** A one-time link to CREEM's customer portal (invoices, payment method, cancel). */
  createPortalLink(customerId: string): Promise<string>;
}

export function signPayload(rawBody: string, secret: string): string {
  return createHmac("sha256", secret).update(rawBody).digest("hex");
}

export function verifySignature(rawBody: string, signature: string | undefined, secret: string): boolean {
  if (!signature) return false;
  const expected = Buffer.from(signPayload(rawBody, secret), "hex");
  const given = Buffer.from(signature, "hex");
  return expected.length === given.length && timingSafeEqual(expected, given);
}

// ---------------------------------------------------------------------------
// Live gateway: https://docs.creem.io/api-reference
// ---------------------------------------------------------------------------

export class HttpCreemGateway implements CreemGateway {
  readonly mode = "live" as const;
  constructor(private apiKey: string, private baseUrl: string) {}

  private async call<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers: {
        "x-api-key": this.apiKey,
        "content-type": "application/json",
        "user-agent": "arctic-express-server/0.1",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    const json = text ? JSON.parse(text) : {};
    if (!res.ok) throw new CreemApiError(res.status, json);
    return json as T;
  }

  async createCheckout(req: CheckoutRequest) {
    const r = await this.call<{ id: string; checkout_url: string }>("POST", "/v1/checkouts", {
      product_id: req.productId,
      request_id: req.requestId,
      metadata: req.metadata,
      success_url: req.successUrl,
      units: req.units,
      trial_period_days: req.trialPeriodDays || undefined,
      customer: req.customerEmail ? { email: req.customerEmail } : undefined,
    });
    return { id: r.id, checkoutUrl: r.checkout_url };
  }

  getCheckout(checkoutId: string) {
    return this.call<Record<string, any>>("GET", `/v1/checkouts?checkout_id=${encodeURIComponent(checkoutId)}`);
  }

  async upgradeSubscription(subscriptionId: string, productId: string) {
    await this.call("POST", `/v1/subscriptions/${subscriptionId}/upgrade`, {
      product_id: productId,
      update_behavior: "proration-charge-immediately",
    });
  }

  async cancelSubscription(subscriptionId: string) {
    await this.call("POST", `/v1/subscriptions/${subscriptionId}/cancel`, {});
  }

  async findCreditAccount(customerId: string, name: string) {
    const r = await this.call<{ items?: { id: string; name: string }[]; data?: { id: string; name: string }[] }>(
      "GET",
      `/v1/customer-credits/accounts?customer_id=${encodeURIComponent(customerId)}&limit=100`,
    );
    const items = r.items ?? r.data ?? [];
    return items.find((a) => a.name.toLowerCase() === name.toLowerCase()) ?? null;
  }

  async createCreditAccount(customerId: string, name: string, unitLabel: string) {
    try {
      return await this.call<{ id: string }>("POST", "/v1/customer-credits/accounts", {
        customer_id: customerId,
        name,
        unit_label: unitLabel,
      });
    } catch (e) {
      // 409 = an account with this name already exists for the customer.
      if (e instanceof CreemApiError && e.status === 409) {
        const existing = await this.findCreditAccount(customerId, name);
        if (existing) return existing;
      }
      throw e;
    }
  }

  private async move(kind: "credit" | "debit", accountId: string, amount: number, reference: string, key: string) {
    try {
      const r = await this.call<{ id: string }>("POST", `/v1/customer-credits/accounts/${accountId}/${kind}`, {
        amount: String(amount),
        reference,
        idempotency_key: key,
      });
      return { transactionId: r.id };
    } catch (e) {
      if (e instanceof CreemApiError && JSON.stringify(e.body).includes("insufficient_balance")) {
        throw new InsufficientCreditsError(accountId);
      }
      throw e;
    }
  }

  credit(accountId: string, amount: number, reference: string, key: string) {
    return this.move("credit", accountId, amount, reference, key);
  }
  debit(accountId: string, amount: number, reference: string, key: string) {
    return this.move("debit", accountId, amount, reference, key);
  }

  async getBalance(accountId: string) {
    const r = await this.call<{ balance: string }>("GET", `/v1/customer-credits/accounts/${accountId}/balance`);
    return Number(r.balance);
  }

  async listCreditEntries(accountId: string, limit: number) {
    const r = await this.call<{ data?: any[]; items?: any[] }>(
      "GET",
      `/v1/customer-credits/accounts/${accountId}/entries?limit=${limit}`,
    );
    const rows = (r.data ?? r.items ?? []).map(
      (e): CreditEntry => ({
        id: e.id,
        transactionId: e.transaction_id ?? null,
        side: e.side,
        amount: Number(e.amount),
        createdAt: e.created_at,
      }),
    );
    return rows.sort((a, b) => b.createdAt.localeCompare(a.createdAt)).slice(0, limit);
  }

  async createPortalLink(customerId: string) {
    const r = await this.call<{ customer_portal_link: string }>("POST", "/v1/customers/billing", { customer_id: customerId });
    return r.customer_portal_link;
  }
}

// ---------------------------------------------------------------------------
// Fake gateway: in-process CREEM for local dev, the frontend team and tests.
// Checkout URLs point at /dev/checkout/:id on this server; "paying" there
// emits the same webhook events CREEM would send.
// ---------------------------------------------------------------------------

interface FakeCheckout extends CheckoutRequest {
  id: string;
  status: "pending" | "completed";
}

export interface FakeProductInfo {
  priceCents: number;
  recurring: boolean;
}

export class FakeCreemGateway implements CreemGateway {
  readonly mode = "fake" as const;
  readonly checkouts = new Map<string, FakeCheckout>();
  private accounts = new Map<string, { customerId: string; name: string; balance: number; entries: CreditEntry[] }>();
  private txByKey = new Map<string, string>();
  private subscriptions = new Map<string, { customerId: string; productId: string; status: string; metadata: Record<string, string> }>();

  constructor(private publicUrl: string, private productInfo: (productId: string) => FakeProductInfo) {}

  async createCheckout(req: CheckoutRequest) {
    const id = newId("ch_fake");
    this.checkouts.set(id, { ...req, id, status: "pending" });
    return { id, checkoutUrl: `${this.publicUrl}/dev/checkout/${id}` };
  }

  async getCheckout(checkoutId: string) {
    const ch = this.checkouts.get(checkoutId);
    if (!ch) throw new CreemApiError(404, { error: "checkout not found" });
    return { id: ch.id, status: ch.status, metadata: ch.metadata, product: { id: ch.productId } };
  }

  /** Simulates the buyer paying. Returns the webhook events CREEM would send, in order. */
  completeCheckout(id: string, email = "buyer@example.test"): Record<string, any>[] {
    const ch = this.checkouts.get(id);
    if (!ch) throw new Error(`unknown fake checkout ${id}`);
    if (ch.status === "completed") return [];
    ch.status = "completed";
    const info = this.productInfo(ch.productId);
    const customer = { id: `cust_fake_${Buffer.from(email).toString("hex").slice(0, 12)}`, email };
    const now = new Date();
    const end = new Date(now.getTime() + 30 * 24 * 3600 * 1000);
    let subscription: Record<string, any> | undefined;
    if (info.recurring) {
      const subId = newId("sub_fake");
      const status = ch.trialPeriodDays ? "trialing" : "active";
      this.subscriptions.set(subId, { customerId: customer.id, productId: ch.productId, status, metadata: ch.metadata });
      subscription = {
        id: subId,
        status,
        product: { id: ch.productId },
        customer,
        metadata: ch.metadata,
        current_period_start_date: now.toISOString(),
        current_period_end_date: end.toISOString(),
      };
    }
    const events: Record<string, any>[] = [
      this.event("checkout.completed", {
        id: ch.id,
        object: "checkout",
        request_id: ch.requestId,
        status: "completed",
        metadata: ch.metadata,
        units: ch.units ?? 1,
        product: { id: ch.productId, price: info.priceCents, currency: "EUR" },
        customer,
        order: { id: newId("ord_fake"), amount: info.priceCents * (ch.units ?? 1), currency: "EUR", status: "paid" },
        subscription: subscription ? { id: subscription.id, status: subscription.status, current_period_end_date: subscription.current_period_end_date } : undefined,
      }),
    ];
    if (subscription?.status === "trialing") events.push(this.event("subscription.trialing", subscription));
    else if (subscription) {
      events.push(this.event("subscription.active", subscription));
      events.push(this.event("subscription.paid", subscription));
    }
    return events;
  }

  /** Simulates the subscription ending (e.g. after cancellation at period end). */
  expireSubscription(subscriptionId: string): Record<string, any> {
    const s = this.subscriptions.get(subscriptionId);
    if (!s) throw new Error(`unknown fake subscription ${subscriptionId}`);
    s.status = "expired";
    return this.event("subscription.expired", {
      id: subscriptionId,
      status: "expired",
      product: { id: s.productId },
      customer: { id: s.customerId },
      metadata: s.metadata,
    });
  }

  private event(eventType: string, object: Record<string, any>) {
    return { id: newId("evt_fake"), eventType, created_at: Date.now(), object };
  }

  async upgradeSubscription(subscriptionId: string, productId: string) {
    const s = this.subscriptions.get(subscriptionId);
    if (!s) throw new CreemApiError(404, { error: "subscription not found" });
    s.productId = productId;
  }

  /** Events CREEM would send after an upgrade. */
  subscriptionUpdatedEvent(subscriptionId: string) {
    const s = this.subscriptions.get(subscriptionId)!;
    return this.event("subscription.update", {
      id: subscriptionId,
      status: s.status,
      product: { id: s.productId },
      customer: { id: s.customerId },
      metadata: s.metadata,
    });
  }

  async cancelSubscription(subscriptionId: string) {
    const s = this.subscriptions.get(subscriptionId);
    if (!s) throw new CreemApiError(404, { error: "subscription not found" });
    s.status = "canceled";
  }

  async findCreditAccount(customerId: string, name: string) {
    for (const [id, a] of this.accounts) if (a.customerId === customerId && a.name === name) return { id };
    return null;
  }

  async createCreditAccount(customerId: string, name: string) {
    const existing = await this.findCreditAccount(customerId, name);
    if (existing) return existing;
    const id = newId("cca_fake");
    this.accounts.set(id, { customerId, name, balance: 0, entries: [] });
    return { id };
  }

  private move(sign: 1 | -1, accountId: string, amount: number, key: string) {
    const prior = this.txByKey.get(key);
    if (prior) return { transactionId: prior };
    const a = this.accounts.get(accountId);
    if (!a) throw new CreemApiError(404, { error: "account not found" });
    if (sign < 0 && a.balance < amount) throw new InsufficientCreditsError(accountId);
    a.balance += sign * amount;
    const transactionId = newId("cct_fake");
    a.entries.unshift({ id: newId("cce_fake"), transactionId, side: sign > 0 ? "credit" : "debit", amount, createdAt: new Date().toISOString() });
    this.txByKey.set(key, transactionId);
    return { transactionId };
  }

  async credit(accountId: string, amount: number, _reference: string, key: string) {
    return this.move(1, accountId, amount, key);
  }
  async debit(accountId: string, amount: number, _reference: string, key: string) {
    return this.move(-1, accountId, amount, key);
  }
  async getBalance(accountId: string) {
    return this.accounts.get(accountId)?.balance ?? 0;
  }
  async listCreditEntries(accountId: string, limit: number) {
    return (this.accounts.get(accountId)?.entries ?? []).slice(0, limit);
  }
  async createPortalLink(customerId: string) {
    return `${this.publicUrl}/dev/portal/${encodeURIComponent(customerId)}`;
  }
}
