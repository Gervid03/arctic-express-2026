import { CATALOG } from "./billing/catalog";
import { Catalog } from "./billing/catalog";
import { FakeCreemGateway, HttpCreemGateway, type CreemGateway } from "./billing/creem";
import type { AppConfig } from "./config";
import { openDb } from "./db/client";
import { createHttpApp } from "./http/app";
import { HttpAgent, StubAgent, type ShoppingAgent } from "./integrations/agent";
import { HttpTracker, StubTracker, type PriceTracker } from "./integrations/tracker";
import type { Ctx } from "./services/context";
import { runDueTrackings } from "./services/tracking";

export interface AppOverrides {
  creem?: CreemGateway;
  agent?: ShoppingAgent;
  tracker?: PriceTracker;
  catalog?: Catalog;
}

export async function createApp(config: AppConfig, overrides: AppOverrides = {}) {
  const { db, close } = await openDb(config);
  const catalog = overrides.catalog ?? Catalog.fromFile(config.creem.productsFile);

  let creem = overrides.creem;
  if (!creem) {
    if (config.creem.mode === "live") {
      if (!config.creem.apiKey) throw new Error("CREEM_MODE=live requires CREEM_API_KEY");
      creem = new HttpCreemGateway(config.creem.apiKey, config.creem.baseUrl);
    } else {
      creem = new FakeCreemGateway(config.publicUrl, (productId) => {
        const key = catalog.keyForProductId(productId);
        const spec = key ? CATALOG[key] : undefined;
        return { priceCents: spec?.priceCents ?? 0, recurring: spec?.billingType === "recurring" };
      });
    }
  }

  const ctx: Ctx = {
    config,
    db,
    creem,
    catalog,
    agent: overrides.agent ?? (config.agentUrl ? new HttpAgent(config.agentUrl) : new StubAgent()),
    tracker: overrides.tracker ?? (config.trackerUrl ? new HttpTracker(config.trackerUrl) : new StubTracker()),
  };
  const app = createHttpApp(ctx);

  let timer: NodeJS.Timeout | undefined;
  const startScheduler = () => {
    timer = setInterval(() => runDueTrackings(ctx).catch((e) => console.error("[scheduler]", e)), 60_000);
  };

  return {
    app,
    ctx,
    startScheduler,
    close: async () => {
      if (timer) clearInterval(timer);
      await close();
    },
  };
}
