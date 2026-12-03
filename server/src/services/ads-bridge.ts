import { eq } from "drizzle-orm";
import { accounts, projects, type Conditions } from "../db/schema";
import { newId } from "../domain/ids";
import type { Ctx } from "./context";
import { sponsoredFor } from "./sellers";

/**
 * Sponsored offers for a project that lives in the Python backend (backend/).
 *
 * The research agent and its projects are in backend/; sellers, credits and CREEM are here. Each backend
 * project gets a shadow project here (id `ext_<n>`, owned by one service account), so the same matching,
 * fairness rules and per-delivery charging apply, and the shadow projects count in the sellers' demand chart.
 */
const BRIDGE_EMAIL = "bridge@backend.internal";

async function bridgeAccountId(ctx: Ctx): Promise<string> {
  const [found] = await ctx.db.select().from(accounts).where(eq(accounts.email, BRIDGE_EMAIL));
  if (found) return found.id;
  const [made] = await ctx.db
    .insert(accounts)
    .values({ id: newId("acc"), kind: "agent", email: BRIDGE_EMAIL, name: "Research backend" })
    .onConflictDoNothing()
    .returning();
  if (made) return made.id;
  const [again] = await ctx.db.select().from(accounts).where(eq(accounts.email, BRIDGE_EMAIL));
  return again.id;
}

export async function sponsoredForExternal(
  ctx: Ctx,
  input: { project_ref: string | number; title?: string; category?: string | null; conditions?: Partial<Conditions>; slots?: number },
) {
  const id = `ext_${input.project_ref}`;
  const conditions: Conditions = { hard: {}, soft: {}, ...(input.conditions ?? {}) } as Conditions;
  const category = input.category ? String(input.category).toLowerCase() : null;
  const title = (input.title ?? id).slice(0, 200);
  const accountId = await bridgeAccountId(ctx);
  await ctx.db
    .insert(projects)
    .values({ id, accountId, title, request: title, category, conditions })
    .onConflictDoUpdate({ target: projects.id, set: { title, category, conditions, updatedAt: new Date() } });
  const [project] = await ctx.db.select().from(projects).where(eq(projects.id, id));
  return sponsoredFor(ctx, project, Math.min(Math.max(input.slots ?? 2, 0), 3));
}
