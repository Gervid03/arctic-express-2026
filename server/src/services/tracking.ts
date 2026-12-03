import { and, count, desc, eq, gt, inArray, lt, or, isNull, sql } from "drizzle-orm";
import { signPayload } from "../billing/creem";
import { candidates, notifications, priceSnapshots, projects, trackings, type Project } from "../db/schema";
import { ENTITLEMENTS } from "../domain/entitlements";
import { ApiError, badRequest } from "../domain/errors";
import { newId, newSecret } from "../domain/ids";
import { logActivity, type Caller, type Ctx } from "./context";
import { effectiveTier, loadCandidate, paymentRequired } from "./projects";

export async function startTracking(
  ctx: Ctx,
  caller: Caller,
  candidateId: string,
  input: { target_price_cents?: number; callback_url?: string },
) {
  const { candidate, project } = await loadCandidate(ctx, caller, candidateId);
  const tier = effectiveTier(caller, project);
  const ent = ENTITLEMENTS[tier];
  if (!ent.tracking) throw paymentRequired(project, tier, "Price tracking", (e) => e.tracking !== null);
  if (input.callback_url && !ent.callbacks) throw paymentRequired(project, tier, "Agent callbacks", (e) => e.callbacks);
  if (input.callback_url && !/^https?:\/\//.test(input.callback_url)) throw badRequest("callback_url must be http(s)");

  const [{ n }] = await ctx.db
    .select({ n: count() })
    .from(trackings)
    .where(and(eq(trackings.projectId, project.id), eq(trackings.active, true)));
  const [already] = await ctx.db.select().from(trackings).where(eq(trackings.candidateId, candidate.id));
  if (!already?.active && n >= ent.tracking.maxTracked)
    throw paymentRequired(project, tier, `Tracking more than ${ent.tracking.maxTracked} items`, (e) => (e.tracking?.maxTracked ?? 0) > n);

  const secret = already?.callbackSecret ?? (input.callback_url ? newSecret("whsec") : null);
  const values = {
    projectId: project.id,
    intervalHours: ent.tracking.intervalHours,
    until: new Date(Date.now() + ent.tracking.days * 86400_000),
    targetPriceCents: input.target_price_cents ?? null,
    callbackUrl: input.callback_url ?? null,
    callbackSecret: secret,
    active: true,
  };
  const [t] = await ctx.db
    .insert(trackings)
    .values({ id: newId("trk"), candidateId: candidate.id, ...values })
    .onConflictDoUpdate({ target: trackings.candidateId, set: values })
    .returning();
  await logActivity(ctx, {
    accountId: caller.account.id,
    projectId: project.id,
    actor: caller.actor,
    type: "tracking.started",
    summary: `${caller.actor === "agent" ? "Agent" : "You"} started tracking ${candidate.title}`,
    data: { target_price_cents: t.targetPriceCents, callback: Boolean(t.callbackUrl) },
  });
  return {
    tracking_id: t.id,
    candidate_id: candidate.id,
    every_hours: t.intervalHours,
    until: t.until,
    target_price_cents: t.targetPriceCents,
    callback_url: t.callbackUrl,
    // Shown so the caller can verify our callbacks: HMAC-SHA256(body, secret) in X-AE-Signature.
    callback_secret: !already && t.callbackSecret ? t.callbackSecret : undefined,
  };
}

export async function stopTracking(ctx: Ctx, caller: Caller, candidateId: string) {
  const { candidate } = await loadCandidate(ctx, caller, candidateId);
  await ctx.db.update(trackings).set({ active: false }).where(eq(trackings.candidateId, candidate.id));
  return { candidate_id: candidate.id, tracking: null };
}

async function fireCallback(url: string, secret: string | null, payload: unknown) {
  const body = JSON.stringify(payload);
  try {
    await fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json", ...(secret && { "x-ae-signature": signPayload(body, secret) }) },
      body,
      signal: AbortSignal.timeout(5000),
    });
  } catch (e) {
    console.warn(`[tracking] callback to ${url} failed:`, (e as Error).message);
  }
}

/**
 * Re-reads prices of tracked candidates in a project (or all active ones when
 * `allActive`), stores snapshots, raises notifications and calls agent callbacks.
 */
export async function recheckProject(ctx: Ctx, project: Project, opts: { allActive?: boolean } = {}) {
  const rows = await ctx.db
    .select({ c: candidates, t: trackings })
    .from(candidates)
    .leftJoin(trackings, eq(trackings.candidateId, candidates.id))
    .where(
      and(
        eq(candidates.projectId, project.id),
        eq(candidates.status, "active"),
        opts.allActive ? undefined : eq(trackings.active, true),
      ),
    );
  if (!rows.length) return { checked: 0, changes: [] as unknown[] };

  const results = await ctx.tracker.recheck(
    rows.map((r) => ({ id: r.c.id, url: r.c.url, last_price_cents: r.c.priceCents, currency: r.c.currency })),
  );
  const changes = [];
  for (const res of results) {
    const row = rows.find((r) => r.c.id === res.id);
    if (!row || res.price_cents === null) continue;
    const before = row.c.priceCents;
    await ctx.db.insert(priceSnapshots).values({
      candidateId: row.c.id,
      priceCents: res.price_cents,
      currency: res.currency,
      capturedAt: new Date(res.captured_at),
      source: "live",
      sourceUrl: res.source_url ?? row.c.url,
    });
    await ctx.db.update(candidates).set({ priceCents: res.price_cents, capturedAt: new Date(res.captured_at) }).where(eq(candidates.id, row.c.id));
    if (row.t) await ctx.db.update(trackings).set({ lastCheckedAt: new Date() }).where(eq(trackings.id, row.t.id));

    if (before === null || res.price_cents >= before) continue;
    const target = row.t?.targetPriceCents ?? null;
    const type = target !== null && res.price_cents <= target ? "target_reached" : "price_drop";
    const pct = Math.round(((before - res.price_cents) / before) * 100);
    const message =
      type === "target_reached"
        ? `${row.c.title} hit your target: €${(res.price_cents / 100).toFixed(2)}`
        : `${row.c.title} dropped ${pct}% to €${(res.price_cents / 100).toFixed(2)}`;
    const change = {
      type,
      project_id: project.id,
      candidate_id: row.c.id,
      title: row.c.title,
      url: row.c.url,
      before_cents: before,
      after_cents: res.price_cents,
      drop_percent: pct,
      target_price_cents: target,
      captured_at: res.captured_at,
    };
    changes.push(change);
    await ctx.db.insert(notifications).values({
      id: newId("ntf"),
      accountId: project.accountId,
      projectId: project.id,
      candidateId: row.c.id,
      type,
      message,
      data: change,
    });
    await logActivity(ctx, { accountId: project.accountId, projectId: project.id, actor: "system", type: `price.${type}`, summary: message, data: change });
    if (row.t?.callbackUrl) await fireCallback(row.t.callbackUrl, row.t.callbackSecret, { event: `price.${type}`, data: change });
  }
  return { checked: results.length, changes };
}

/** Runs trackings that are due. Called by the scheduler every minute. */
export async function runDueTrackings(ctx: Ctx) {
  const now = new Date();
  await ctx.db.update(trackings).set({ active: false }).where(and(eq(trackings.active, true), lt(trackings.until, now)));
  const due = await ctx.db
    .select({ projectId: trackings.projectId })
    .from(trackings)
    .where(
      and(
        eq(trackings.active, true),
        gt(trackings.until, now),
        or(isNull(trackings.lastCheckedAt), lt(trackings.lastCheckedAt, sql`now() - (${trackings.intervalHours} * interval '1 hour')`)),
      ),
    );
  const ids = [...new Set(due.map((d) => d.projectId))];
  if (!ids.length) return 0;
  const ps = await ctx.db.select().from(projects).where(inArray(projects.id, ids));
  for (const p of ps) await recheckProject(ctx, p);
  return ps.length;
}

export async function listNotifications(ctx: Ctx, caller: Caller, unreadOnly: boolean) {
  return ctx.db
    .select()
    .from(notifications)
    .where(and(eq(notifications.accountId, caller.account.id), unreadOnly ? isNull(notifications.readAt) : undefined))
    .orderBy(desc(notifications.createdAt))
    .limit(100);
}

export async function markNotificationRead(ctx: Ctx, caller: Caller, id: string) {
  const [n] = await ctx.db
    .update(notifications)
    .set({ readAt: new Date() })
    .where(and(eq(notifications.id, id), eq(notifications.accountId, caller.account.id)))
    .returning();
  if (!n) throw new ApiError(404, "not_found", "Notification not found");
  return n;
}
