import { and, asc, count, desc, eq, isNotNull, ne, sql } from "drizzle-orm";
import { candidates, messages, notifications, priceSnapshots, projects, trackings, type Account, type Candidate, type Conditions, type Project } from "../db/schema";
import { activePass, isPassTerm,
  ENTITLEMENTS,
  PLAN_INFO,
  TIERS,
  TIER_CREDIT_PRICE,
  fitsSlots,
  freeSlots,
  maxTier,
  minTierFor,
  type Plan,
  type Tier,
  type TierEntitlements,
} from "../domain/entitlements";
import { ApiError, badRequest, notFound } from "../domain/errors";
import { newId } from "../domain/ids";
import type { CandidateInput } from "../integrations/agent";
import { effectivePlan } from "./accounts";
import { logActivity, type Caller, type Ctx } from "./context";
import { sponsoredFor } from "./sellers";
import { paymentOptions, purchaseTier } from "./wallet";

/** Effective tier = max(slot tier, tier bought with credits). Projects with neither run as scout. */
export function effectiveTier(_caller: Caller, project: Project): Tier {
  return maxTier(project.slotTier, activePass(project)) ?? "scout";
}

// ---------------------------------------------------------------- slots

async function slotTiersInUse(ctx: Ctx, accountId: string, excludeProjectId?: string): Promise<Tier[]> {
  const rows = await ctx.db
    .select({ slotTier: projects.slotTier })
    .from(projects)
    .where(
      and(
        eq(projects.accountId, accountId),
        eq(projects.status, "active"),
        isNotNull(projects.slotTier),
        excludeProjectId ? ne(projects.id, excludeProjectId) : undefined,
      ),
    );
  return rows.map((r) => r.slotTier as Tier);
}

export async function slotSummary(ctx: Ctx, account: Account) {
  const plan = effectivePlan(account);
  const used = await slotTiersInUse(ctx, account.id);
  return {
    plan,
    total: PLAN_INFO[plan].slots,
    used: Object.fromEntries(TIERS.map((t) => [t, used.filter((u) => u === t).length])),
    free: freeSlots(PLAN_INFO[plan].slots, used),
    note: "null = unlimited. A higher slot can host a lower tier. Archiving a project frees its slot.",
  };
}

/** Plan that has a slot for this tier, to suggest when slots run out. */
function planFor(tier: Tier): Plan {
  return tier === "concierge" ? "pro" : tier === "hunter" ? "plus" : "plus";
}

function slotUnavailable(plan: Plan, tier: Tier, projectId?: string) {
  const suggested = planFor(tier);
  return new ApiError(402, "slot_unavailable", `No free ${tier} slot on the ${PLAN_INFO[plan].name} plan.`, {
    plan,
    tier,
    slots: PLAN_INFO[plan].slots,
    options: [
      {
        method: "wallet",
        description: `Pay ${tier} for this one project with wallet credits.`,
        cost_credits: TIER_CREDIT_PRICE[tier],
        call: projectId
          ? { method: "POST", path: `/api/projects/${projectId}/purchase`, body: { tier } }
          : { method: "POST", path: "/api/projects", body: { tier, pay_with: "wallet" } },
        mcp_tool: projectId ? "purchase_tier" : "create_project",
      },
      ...(plan !== "pro"
        ? [
            {
              method: "subscription",
              description: `A human subscribes to ${PLAN_INFO[suggested].name} (${PLAN_INFO[suggested].slots[tier] ?? "unlimited"} ${tier} slots).`,
              call: { method: "POST", path: "/api/billing/checkout", body: { product: PLAN_INFO[suggested].productKey } },
              mcp_tool: "get_checkout_link",
            },
          ]
        : []),
      { method: "archive", description: "Archive a finished project to free its slot: PATCH /api/projects/{id} {\"status\":\"archived\"}" },
    ],
  });
}

/** Put a project on a slot of `tier` (or take it off with null). */
export async function assignSlot(ctx: Ctx, caller: Caller, project: Project, tier: Tier | null) {
  if (tier !== null && !TIERS.includes(tier)) throw badRequest("tier must be scout, hunter, concierge or null");
  if (project.status !== "active") throw badRequest("Only active projects can use a slot");
  const plan = effectivePlan(caller.account);
  if (tier !== null) {
    const used = await slotTiersInUse(ctx, caller.account.id, project.id);
    if (!fitsSlots(PLAN_INFO[plan].slots, [...used, tier])) throw slotUnavailable(plan, tier, project.id);
  }
  await ctx.db.update(projects).set({ slotTier: tier, updatedAt: new Date() }).where(eq(projects.id, project.id));
  await logActivity(ctx, {
    accountId: caller.account.id,
    projectId: project.id,
    actor: caller.actor,
    type: "project.slot_assigned",
    summary: tier ? `${caller.actor === "agent" ? "Agent" : "You"} put the project on a ${tier} slot` : "Project released its slot",
  });
  return projectView(caller, await loadProject(ctx, caller, project.id));
}

/**
 * After a plan change, demote the newest projects until everything fits the new plan.
 * Returns the projects that changed.
 */
export async function reconcileSlots(ctx: Ctx, accountId: string, plan: Plan) {
  const rows = await ctx.db
    .select()
    .from(projects)
    .where(and(eq(projects.accountId, accountId), eq(projects.status, "active"), isNotNull(projects.slotTier)))
    .orderBy(asc(projects.createdAt));
  const slots = PLAN_INFO[plan].slots;
  const kept: Tier[] = [];
  const changed: { project_id: string; from: Tier; to: Tier | null }[] = [];
  for (const p of rows) {
    let tier: Tier | null = p.slotTier as Tier;
    while (tier && !fitsSlots(slots, [...kept, tier])) tier = TIERS[TIERS.indexOf(tier) - 1] ?? null;
    if (tier) kept.push(tier);
    if (tier !== p.slotTier) {
      changed.push({ project_id: p.id, from: p.slotTier as Tier, to: tier });
      await ctx.db.update(projects).set({ slotTier: tier, updatedAt: new Date() }).where(eq(projects.id, p.id));
      const message = `"${p.title}" moved from ${p.slotTier} to ${tier ?? "no slot"} because the plan changed to ${PLAN_INFO[plan].name}.`;
      await ctx.db.insert(notifications).values({ id: newId("ntf"), accountId, projectId: p.id, type: "slot_downgraded", message });
      await logActivity(ctx, { accountId, projectId: p.id, actor: "system", type: "project.slot_downgraded", summary: message });
    }
  }
  return changed;
}

/** The standard 402 an agent receives when a feature is locked. */
export function paymentRequired(project: Project, current: Tier, feature: string, pred: (e: TierEntitlements) => boolean) {
  const required = minTierFor(pred) ?? "concierge";
  return new ApiError(402, "payment_required", `${feature} requires the ${required} tier (this project has ${current}).`, {
    feature,
    current_tier: current,
    required_tier: required,
    options: paymentOptions(project, required),
    docs: "/api/pricing",
  });
}

export async function loadProject(ctx: Ctx, caller: Caller, id: string): Promise<Project> {
  const [p] = await ctx.db.select().from(projects).where(and(eq(projects.id, id), eq(projects.accountId, caller.account.id)));
  if (!p) throw notFound("Project");
  return p;
}

export async function loadCandidate(ctx: Ctx, caller: Caller, id: string) {
  const [row] = await ctx.db
    .select({ candidate: candidates, project: projects })
    .from(candidates)
    .innerJoin(projects, eq(candidates.projectId, projects.id))
    .where(and(eq(candidates.id, id), eq(projects.accountId, caller.account.id)));
  if (!row) throw notFound("Candidate");
  return row;
}

export function projectView(caller: Caller, p: Project, extra: Record<string, unknown> = {}) {
  const tier = effectiveTier(caller, p);
  return {
    id: p.id,
    title: p.title,
    request: p.request,
    category: p.category,
    status: p.status,
    conditions: p.conditions,
    tier,
    tier_source: activePass(p) === tier ? "pass" : p.slotTier ? "slot" : "none",
    slot_tier: p.slotTier,
    purchased_tier: activePass(p),
    pass: p.purchasedTier
      ? { tier: p.purchasedTier, until: p.purchasedUntil, active: activePass(p) !== null }
      : null,
    entitlements: ENTITLEMENTS[tier],
    created_at: p.createdAt,
    updated_at: p.updatedAt,
    links: {
      self: `/api/projects/${p.id}`,
      chat: `/api/projects/${p.id}/chat`,
      candidates: `/api/projects/${p.id}/candidates`,
      purchase: `/api/projects/${p.id}/purchase`,
      checkout: `/api/projects/${p.id}/checkout`,
      slot: `/api/projects/${p.id}/slot`,
      activity: `/api/projects/${p.id}/activity`,
    },
    ...extra,
  };
}

export async function listProjects(ctx: Ctx, caller: Caller) {
  const rows = await ctx.db.select().from(projects).where(eq(projects.accountId, caller.account.id)).orderBy(desc(projects.createdAt));
  return rows.map((p) => projectView(caller, p));
}

export async function createProject(
  ctx: Ctx,
  caller: Caller,
  input: {
    title?: string;
    request?: string;
    category?: string;
    /** Tier to open the project at. Default scout. */
    tier?: Tier;
    /** "slot" (default): use one of the plan's slots. "wallet": pay this project's tier with credits. */
    pay_with?: "slot" | "wallet";
    /** With pay_with "wallet": pass length, 30 (default) or 90 days. */
    term_days?: number;
    conditions?: Partial<Conditions>;
  },
  idempotencyKey?: string,
) {
  const title = input.title?.trim() || input.request?.trim().slice(0, 80);
  if (!title) throw badRequest("title or request is required");
  const tier: Tier = input.tier ?? "scout";
  if (!(tier in ENTITLEMENTS)) throw badRequest("tier must be scout, hunter or concierge");
  const payWith = input.pay_with ?? "slot";
  if (payWith !== "slot" && payWith !== "wallet") throw badRequest("pay_with must be slot or wallet");

  const plan = effectivePlan(caller.account);
  if (payWith === "slot") {
    const used = await slotTiersInUse(ctx, caller.account.id);
    if (!fitsSlots(PLAN_INFO[plan].slots, [...used, tier])) throw slotUnavailable(plan, tier);
  }

  const [p] = await ctx.db
    .insert(projects)
    .values({
      id: newId("prj"),
      accountId: caller.account.id,
      title,
      request: input.request ?? null,
      category: input.category?.toLowerCase() ?? null,
      conditions: { hard: input.conditions?.hard ?? {}, soft: input.conditions?.soft ?? {} },
      slotTier: payWith === "slot" ? tier : null,
    })
    .returning();
  await logActivity(ctx, {
    accountId: caller.account.id,
    projectId: p.id,
    actor: caller.actor,
    type: "project.created",
    summary: `${caller.actor === "agent" ? "Agent" : "You"} created "${title}"`,
  });

  let purchase: unknown = null;
  if (payWith === "wallet") {
    try {
      const term = input.term_days ?? 30;
      if (!isPassTerm(term)) throw badRequest("term_days must be 30 or 90");
      purchase = await purchaseTier(ctx, caller, p, tier, term, idempotencyKey);
    } catch (e) {
      await ctx.db.delete(projects).where(eq(projects.id, p.id));
      throw e;
    }
  }
  const fresh = await loadProject(ctx, caller, p.id);
  return projectView(caller, fresh, { purchase, next: { call: `POST /api/projects/${p.id}/chat`, body: { message: input.request ?? title } } });
}

export async function updateProject(
  ctx: Ctx,
  caller: Caller,
  project: Project,
  patch: { title?: string; category?: string; status?: "active" | "archived"; conditions?: Partial<Conditions>; replace_conditions?: boolean },
) {
  const conditions = patch.conditions
    ? patch.replace_conditions
      ? { hard: patch.conditions.hard ?? {}, soft: patch.conditions.soft ?? {}, intent: patch.conditions.intent, avoid: patch.conditions.avoid, ad_preferences: patch.conditions.ad_preferences }
      : {
          ...project.conditions,
          ...patch.conditions,
          hard: { ...project.conditions.hard, ...patch.conditions.hard },
          soft: { ...project.conditions.soft, ...patch.conditions.soft },
        }
    : undefined;
  // Re-opening an archived project needs its slot back.
  if (patch.status === "active" && project.status === "archived" && project.slotTier) {
    const plan = effectivePlan(caller.account);
    const used = await slotTiersInUse(ctx, caller.account.id, project.id);
    if (!fitsSlots(PLAN_INFO[plan].slots, [...used, project.slotTier])) throw slotUnavailable(plan, project.slotTier, project.id);
  }
  const [p] = await ctx.db
    .update(projects)
    .set({
      ...(patch.title && { title: patch.title }),
      ...(patch.category && { category: patch.category.toLowerCase() }),
      ...(patch.status && { status: patch.status }),
      ...(conditions && { conditions }),
      updatedAt: new Date(),
    })
    .where(eq(projects.id, project.id))
    .returning();
  if (conditions)
    await logActivity(ctx, {
      accountId: caller.account.id,
      projectId: project.id,
      actor: caller.actor,
      type: "project.conditions_set",
      summary: `${caller.actor === "agent" ? "Agent" : "You"} set conditions directly`,
      data: conditions,
    });
  return projectView(caller, p);
}

function candidateView(c: Candidate, tracking?: { targetPriceCents: number | null; active: boolean } | null) {
  return {
    id: c.id,
    url: c.url,
    site: c.site,
    title: c.title,
    brand: c.brand,
    image_url: c.imageUrl,
    price_cents: c.priceCents,
    currency: c.currency,
    attributes: c.attributes,
    score: c.score,
    reason: c.reason,
    matched: c.matched,
    violated: c.violated,
    status: c.status,
    sponsored: false,
    tracking: tracking?.active ? { active: true, target_price_cents: tracking.targetPriceCents } : null,
    provenance: { source_url: c.sourceUrl ?? c.url, captured_at: c.capturedAt },
  };
}

async function upsertCandidates(ctx: Ctx, projectId: string, items: CandidateInput[]) {
  for (const item of items) {
    const capturedAt = item.captured_at ? new Date(item.captured_at) : new Date();
    const values = {
      site: item.site ?? new URL(item.url).hostname,
      title: item.title,
      brand: item.brand ?? null,
      imageUrl: item.image_url ?? null,
      priceCents: item.price_cents ?? null,
      currency: item.currency ?? null,
      attributes: item.attributes ?? {},
      score: item.score ?? null,
      reason: item.reason ?? null,
      matched: item.matched ?? [],
      violated: item.violated ?? [],
      sourceUrl: item.source_url ?? item.url,
      capturedAt,
    };
    const [c] = await ctx.db
      .insert(candidates)
      .values({ id: newId("cand"), projectId, url: item.url, ...values })
      .onConflictDoUpdate({ target: [candidates.projectId, candidates.url], set: values })
      .returning();
    if (item.price_cents != null) {
      await ctx.db.insert(priceSnapshots).values({
        candidateId: c.id,
        priceCents: item.price_cents,
        currency: item.currency ?? "EUR",
        capturedAt,
        source: "agent",
        sourceUrl: item.source_url ?? item.url,
      });
    }
  }
}

export async function chat(ctx: Ctx, caller: Caller, project: Project, input: { message?: string; answers?: Record<string, unknown> }) {
  const message = input.message?.trim() || (input.answers ? `Answers: ${JSON.stringify(input.answers)}` : "");
  if (!message) throw badRequest("message or answers is required");
  const tier = effectiveTier(caller, project);
  const ent = ENTITLEMENTS[tier];

  if (ent.chatMessages !== null) {
    const [{ n }] = await ctx.db
      .select({ n: count() })
      .from(messages)
      .where(and(eq(messages.projectId, project.id), eq(messages.role, "user")));
    if (n >= ent.chatMessages)
      throw paymentRequired(project, tier, `More than ${ent.chatMessages} chat messages`, (e) => e.chatMessages === null || e.chatMessages > n);
  }

  await ctx.db.insert(messages).values({ id: newId("msg"), projectId: project.id, role: "user", actor: caller.actor, content: message, data: input.answers ?? null });
  const history = await ctx.db
    .select({ role: messages.role, content: messages.content })
    .from(messages)
    .where(eq(messages.projectId, project.id))
    .orderBy(asc(messages.createdAt))
    .limit(40);
  const existing = await ctx.db
    .select({ url: candidates.url, title: candidates.title, price_cents: candidates.priceCents, status: candidates.status })
    .from(candidates)
    .where(eq(candidates.projectId, project.id));

  const out = await ctx.agent.chat({
    project: { id: project.id, title: project.title, request: project.request, category: project.category },
    message,
    answers: input.answers,
    conditions: project.conditions,
    history: history.slice(0, -1),
    existing_candidates: existing,
    entitlements: { max_candidates: ent.maxCandidates, search_budget: ent.searchBudget },
  });

  await upsertCandidates(ctx, project.id, out.candidates.slice(0, ent.maxCandidates));
  // The shopping agent owns hard/soft extraction. Preserve server-side project controls when an
  // older agent implementation returns only those two buckets.
  const nextConditions: Conditions = {
    ...project.conditions,
    ...out.conditions,
    hard: out.conditions.hard,
    soft: out.conditions.soft,
  };
  await ctx.db
    .update(projects)
    .set({ conditions: nextConditions, category: out.category?.toLowerCase() ?? project.category, updatedAt: new Date() })
    .where(eq(projects.id, project.id));
  await ctx.db.insert(messages).values({
    id: newId("msg"),
    projectId: project.id,
    role: "assistant",
    actor: "system",
    content: out.reply,
    data: { questions: out.questions ?? [], usage: out.usage ?? null },
  });
  await logActivity(ctx, {
    accountId: caller.account.id,
    projectId: project.id,
    actor: caller.actor,
    type: "project.chat",
    summary: `${caller.actor === "agent" ? "Agent" : "You"}: "${message.slice(0, 60)}"`,
  });

  const fresh = await loadProject(ctx, caller, project.id);
  const list = await listCandidates(ctx, caller, fresh);
  return { reply: out.reply, questions: out.questions ?? [], conditions: nextConditions, category: fresh.category, ...list, usage: out.usage ?? null };
}

export async function listCandidates(ctx: Ctx, caller: Caller, project: Project, opts: { includeRejected?: boolean } = {}) {
  const tier = effectiveTier(caller, project);
  const ent = ENTITLEMENTS[tier];
  const rows = await ctx.db
    .select({ c: candidates, t: trackings })
    .from(candidates)
    .leftJoin(trackings, eq(trackings.candidateId, candidates.id))
    .where(and(eq(candidates.projectId, project.id), opts.includeRejected ? undefined : eq(candidates.status, "active")))
    .orderBy(sql`${candidates.score} desc nulls last`, asc(candidates.createdAt))
    .limit(ent.maxCandidates);
  const sponsored = await sponsoredFor(ctx, project, ent.sponsoredSlots);
  return { tier, candidates: rows.map((r) => candidateView(r.c, r.t)), sponsored };
}

export async function setCandidateStatus(ctx: Ctx, caller: Caller, id: string, status: "active" | "rejected") {
  const { candidate, project } = await loadCandidate(ctx, caller, id);
  const [c] = await ctx.db.update(candidates).set({ status }).where(eq(candidates.id, candidate.id)).returning();
  await logActivity(ctx, {
    accountId: caller.account.id,
    projectId: project.id,
    actor: caller.actor,
    type: `candidate.${status}`,
    summary: `${caller.actor === "agent" ? "Agent" : "You"} ${status === "rejected" ? "rejected" : "restored"} ${candidate.title}`,
  });
  return candidateView(c);
}

export async function priceHistory(ctx: Ctx, caller: Caller, id: string, requestedDays?: number) {
  const { candidate, project } = await loadCandidate(ctx, caller, id);
  const tier = effectiveTier(caller, project);
  const ent = ENTITLEMENTS[tier];
  if (ent.priceHistoryDays === 0) throw paymentRequired(project, tier, "Price history", (e) => e.priceHistoryDays > 0);
  const days = Math.min(requestedDays ?? ent.priceHistoryDays, ent.priceHistoryDays);

  const [hasArchive] = await ctx.db
    .select({ id: priceSnapshots.id })
    .from(priceSnapshots)
    .where(and(eq(priceSnapshots.candidateId, candidate.id), eq(priceSnapshots.source, "time_machine")))
    .limit(1);
  if (!hasArchive) {
    const past = await ctx.tracker.history(candidate.url, ent.priceHistoryDays);
    if (past.length)
      await ctx.db.insert(priceSnapshots).values(
        past.map((s) => ({
          candidateId: candidate.id,
          priceCents: s.price_cents,
          currency: s.currency,
          capturedAt: new Date(s.captured_at),
          source: s.source,
          sourceUrl: s.source_url ?? null,
        })),
      );
  }
  const since = new Date(Date.now() - days * 86400_000);
  const snaps = (
    await ctx.db.select().from(priceSnapshots).where(eq(priceSnapshots.candidateId, candidate.id)).orderBy(asc(priceSnapshots.capturedAt))
  ).filter((s) => s.capturedAt >= since);

  const prices = snaps.map((s) => s.priceCents);
  const current = candidate.priceCents ?? prices.at(-1) ?? null;
  const min = prices.length ? Math.min(...prices) : null;
  const max = prices.length ? Math.max(...prices) : null;
  const avg = prices.length ? Math.round(prices.reduce((a, b) => a + b, 0) / prices.length) : null;
  let verdict: "good_time_to_buy" | "average" | "wait" | "unknown" = "unknown";
  if (current !== null && min !== null && avg !== null) verdict = current <= min * 1.05 ? "good_time_to_buy" : current <= avg ? "average" : "wait";

  return {
    candidate_id: candidate.id,
    range_days: days,
    summary: { current_cents: current, min_cents: min, max_cents: max, avg_cents: avg, verdict },
    snapshots: snaps.map((s) => ({ price_cents: s.priceCents, currency: s.currency, captured_at: s.capturedAt, source: s.source, source_url: s.sourceUrl })),
  };
}

export async function listMessages(ctx: Ctx, project: Project) {
  return ctx.db.select().from(messages).where(eq(messages.projectId, project.id)).orderBy(asc(messages.createdAt));
}
