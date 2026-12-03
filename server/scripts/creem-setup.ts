/**
 * Creates the CREEM products this server sells and writes their ids to creem.products.json.
 *
 *   npm run creem:setup                 # uses CREEM_API_KEY from .env
 *   npm run creem:setup -- --sync       # re-send existing products after a price change
 *   npm run creem:setup -- --sandbox    # first creates a keyless CREEM test sandbox
 *
 * --sandbox calls POST https://test-api.creem.io/v1/sandboxes (no signup). It prints a
 * claim URL: a human must claim the store within 7 days or the key is deleted.
 * The new key is written to .env (gitignored), never to creem.products.json.
 */
import { appendFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { CATALOG, type ProductKey } from "../src/billing/catalog";

const base = (process.env.CREEM_API_BASE ?? "https://test-api.creem.io").replace(/\/$/, "");
const outFile = process.env.CREEM_PRODUCTS_FILE ?? "./creem.products.json";
const headers = { "content-type": "application/json", "user-agent": "arctic-express-setup/0.1" };

function loadDotEnv() {
  if (!existsSync(".env")) return;
  for (const line of readFileSync(".env", "utf8").split("\n")) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
    if (m && !process.env[m[1]]) process.env[m[1]] = m[2].replace(/^['"]|['"]$/g, "");
  }
}

async function createSandbox() {
  const res = await fetch(`${base}/v1/sandboxes`, { method: "POST", headers });
  const json = (await res.json()) as Record<string, string>;
  if (!res.ok) throw new Error(`sandbox creation failed (${res.status}): ${JSON.stringify(json)}`);
  appendFileSync(".env", `\nCREEM_MODE=live\nCREEM_API_KEY=${json.apiKey}\nCREEM_API_BASE=${base}\n`);
  writeFileSync(".creem-claim.json", JSON.stringify({ storeId: json.storeId, claimToken: json.claimToken, claimUrl: json.claimUrl, expiresAt: json.expiresAt }, null, 2));
  console.log(`Sandbox store ${json.storeId} created. API key saved to .env.`);
  console.log(`IMPORTANT: claim it before ${json.expiresAt}: open ${json.claimUrl} and paste the claim token from .creem-claim.json`);
  return json.apiKey;
}

async function main() {
  loadDotEnv();
  let apiKey = process.env.CREEM_API_KEY;
  if (process.argv.includes("--sandbox")) apiKey = await createSandbox();
  if (!apiKey) throw new Error("Set CREEM_API_KEY in .env, or run with --sandbox");
  if (!apiKey.startsWith("creem_test_") && !process.argv.includes("--allow-live"))
    throw new Error("Refusing to create products with a non-test key. Pass --allow-live if you really mean it.");

  const existing = existsSync(outFile) ? JSON.parse(readFileSync(outFile, "utf8")) : { products: {} };
  const products: Partial<Record<ProductKey, string>> = existing.products ?? {};

  for (const spec of Object.values(CATALOG)) {
    // CREEM's minimum price is €1; cheaper items (scout passes) are sold for wallet credits only.
    if (spec.priceCents < 100) {
      console.log(`- ${spec.key} skipped: ${spec.priceCents} cents is below CREEM's minimum (wallet only)`);
      continue;
    }
    // --sync re-sends existing products (CREEM upserts by external_id) so price or text changes apply.
    if (products[spec.key] && !process.argv.includes("--sync")) {
      console.log(`✓ ${spec.key} already exists (${products[spec.key]})`);
      continue;
    }
    const res = await fetch(`${base}/v1/products`, {
      method: "POST",
      headers: { ...headers, "x-api-key": apiKey },
      body: JSON.stringify({
        name: spec.name,
        description: spec.description,
        price: spec.priceCents,
        currency: spec.currency,
        billing_type: spec.billingType,
        // CREEM rejects billing_period on one-time products.
        ...(spec.billingType === "recurring" && { billing_period: spec.billingPeriod }),
        tax_mode: "inclusive",
        tax_category: "saas",
        external_id: `arctic-express:${spec.key}`,
      }),
    });
    const json = (await res.json()) as { id?: string };
    if (!res.ok || !json.id) throw new Error(`creating ${spec.key} failed (${res.status}): ${JSON.stringify(json)}`);
    const had = products[spec.key];
    products[spec.key] = json.id;
    console.log(had ? `↻ ${spec.key} → ${json.id}${had === json.id ? "" : ` (was ${had})`} at ${spec.priceCents} cents` : `+ ${spec.key} → ${json.id}`);
    // Save after every product so a later failure doesn't lose ids.
    writeFileSync(outFile, JSON.stringify({ base, createdAt: new Date().toISOString(), products }, null, 2) + "\n");
  }

  writeFileSync(outFile, JSON.stringify({ base, createdAt: new Date().toISOString(), products }, null, 2) + "\n");
  console.log(`\nWrote ${outFile}.`);
  console.log("Next: forward webhooks locally with `creem listen --forward-to http://localhost:8787/api/webhooks/creem`");
  console.log("and put the printed signing secret in .env as CREEM_WEBHOOK_SECRET.");
}

main().catch((e) => {
  console.error(e.message);
  process.exit(1);
});
