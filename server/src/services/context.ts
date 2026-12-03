import type { Catalog } from "../billing/catalog";
import type { CreemGateway } from "../billing/creem";
import type { AppConfig } from "../config";
import type { DB } from "../db/client";
import type { Account } from "../db/schema";
import { activities } from "../db/schema";
import { newId } from "../domain/ids";
import type { ShoppingAgent } from "../integrations/agent";
import type { PriceTracker } from "../integrations/tracker";

/** Everything a service needs. Built once in createApp(); swapped for fakes in tests. */
export interface Ctx {
  config: AppConfig;
  db: DB;
  creem: CreemGateway;
  catalog: Catalog;
  agent: ShoppingAgent;
  tracker: PriceTracker;
}

/** The caller of a request: whose account, and whether a human or an agent is acting. */
export interface Caller {
  account: Account;
  actor: "human" | "agent";
  keyId: string;
}

export async function logActivity(
  ctx: Ctx,
  a: { accountId: string; projectId?: string | null; actor: "human" | "agent" | "system"; type: string; summary: string; data?: unknown },
) {
  await ctx.db.insert(activities).values({
    id: newId("act"),
    accountId: a.accountId,
    projectId: a.projectId ?? null,
    actor: a.actor,
    type: a.type,
    summary: a.summary,
    data: a.data ?? null,
  });
}
