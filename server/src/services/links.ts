import { eq, sql } from "drizzle-orm";
import { customAlphabet } from "nanoid";
import { payments, shortLinks, type ShortLink } from "../db/schema";
import type { Ctx } from "./context";

// No look-alike characters (0/o, 1/l/i), so a link can be read out loud or typed from a phone.
const code = customAlphabet("23456789abcdefghjkmnpqrstuvwxyz", 7);

/** CREEM checkout sessions do not live forever; neither do links to them. */
export const SHORT_LINK_TTL_HOURS = 24;

export async function createShortLink(
  ctx: Ctx,
  input: { targetUrl: string; accountId?: string | null; paymentId?: string | null; createdBy?: ShortLink["createdBy"]; ttlHours?: number },
) {
  const ttl = input.ttlHours ?? SHORT_LINK_TTL_HOURS;
  const expiresAt = new Date(Date.now() + ttl * 3600 * 1000);
  for (let attempt = 0; attempt < 5; attempt++) {
    const [row] = await ctx.db
      .insert(shortLinks)
      .values({
        code: code(),
        targetUrl: input.targetUrl,
        accountId: input.accountId ?? null,
        paymentId: input.paymentId ?? null,
        createdBy: input.createdBy ?? "system",
        expiresAt,
      })
      .onConflictDoNothing()
      .returning();
    if (row) return { code: row.code, url: shortUrl(ctx, row.code), expiresAt };
  }
  throw new Error("could not allocate a short link code");
}

export const shortUrl = (ctx: Ctx, c: string) => `${ctx.config.publicUrl}/c/${c}`;

export type Resolution =
  | { kind: "redirect"; url: string }
  | { kind: "paid" }
  | { kind: "expired" }
  | { kind: "not_found" };

/** Resolves a code and counts the click. Paid checkouts are not reopened. */
export async function resolveShortLink(ctx: Ctx, c: string): Promise<Resolution> {
  const [link] = await ctx.db.select().from(shortLinks).where(eq(shortLinks.code, c.toLowerCase()));
  if (!link) return { kind: "not_found" };
  await ctx.db
    .update(shortLinks)
    .set({ clicks: sql`${shortLinks.clicks} + 1`, lastClickedAt: new Date() })
    .where(eq(shortLinks.code, link.code));
  if (link.paymentId) {
    const [p] = await ctx.db.select({ status: payments.status }).from(payments).where(eq(payments.id, link.paymentId));
    if (p?.status === "completed") return { kind: "paid" };
  }
  if (link.expiresAt && link.expiresAt < new Date()) return { kind: "expired" };
  return { kind: "redirect", url: link.targetUrl };
}

export async function linkStats(ctx: Ctx, paymentId: string) {
  const [link] = await ctx.db.select().from(shortLinks).where(eq(shortLinks.paymentId, paymentId));
  if (!link) return null;
  return {
    short_url: shortUrl(ctx, link.code),
    clicks: link.clicks,
    last_clicked_at: link.lastClickedAt,
    expires_at: link.expiresAt,
    created_by: link.createdBy,
  };
}
