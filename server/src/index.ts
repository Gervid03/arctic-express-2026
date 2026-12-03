import { serve } from "@hono/node-server";
import { createApp } from "./app";
import { loadConfig } from "./config";

const config = loadConfig();
const { app, ctx, startScheduler } = await createApp(config);
if (config.scheduler) startScheduler();

serve({ fetch: app.fetch, port: config.port }, () => {
  console.log(`Arctic Express server on ${config.publicUrl}`);
  console.log(`  CREEM: ${ctx.creem.mode}${ctx.creem.mode === "fake" ? " (checkouts at /dev/checkout/:id)" : ` (${config.creem.baseUrl})`}`);
  console.log(`  Agent: ${config.agentUrl ?? "stub"} | Tracker: ${config.trackerUrl ?? "stub"} | DB: ${config.databaseUrl ? "postgres" : config.pgliteDir}`);
  console.log(`  For agents: ${config.publicUrl}/SKILL.md · MCP: ${config.publicUrl}/mcp`);
});
