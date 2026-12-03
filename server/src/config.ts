export type CreemMode = "fake" | "live";

export interface AppConfig {
  port: number;
  publicUrl: string;
  /** Postgres connection string. When empty, an embedded PGlite database is used. */
  databaseUrl?: string;
  /** PGlite data directory, or "memory://" for an in-memory database. */
  pgliteDir: string;
  creem: {
    /** "fake" simulates CREEM in-process (no network); "live" calls the CREEM API. */
    mode: CreemMode;
    apiKey?: string;
    baseUrl: string;
    webhookSecret?: string;
    productsFile: string;
  };
  /** Part 1 (shopping agent) HTTP endpoint. When empty, a stub agent is used. */
  agentUrl?: string;
  /** Part 2 (tracking / Time Machine) HTTP endpoint. When empty, a stub tracker is used. */
  trackerUrl?: string;
  /** Run the background tracking scheduler. */
  scheduler: boolean;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): AppConfig {
  const port = Number(env.PORT ?? 8787);
  const apiKey = env.CREEM_API_KEY || undefined;
  return {
    port,
    publicUrl: (env.PUBLIC_URL ?? `http://localhost:${port}`).replace(/\/$/, ""),
    databaseUrl: env.DATABASE_URL || undefined,
    pgliteDir: env.PGLITE_DIR ?? "./.data/pglite",
    creem: {
      mode: (env.CREEM_MODE as CreemMode) ?? (apiKey ? "live" : "fake"),
      apiKey,
      baseUrl: (env.CREEM_API_BASE ?? "https://test-api.creem.io").replace(/\/$/, ""),
      webhookSecret: env.CREEM_WEBHOOK_SECRET || undefined,
      productsFile: env.CREEM_PRODUCTS_FILE ?? "./creem.products.json",
    },
    agentUrl: env.AGENT_URL || undefined,
    trackerUrl: env.TRACKER_URL || undefined,
    scheduler: env.SCHEDULER !== "off",
  };
}
