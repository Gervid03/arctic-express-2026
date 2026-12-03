import { mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { PGlite } from "@electric-sql/pglite";
import { drizzle as drizzlePglite, type PgliteDatabase } from "drizzle-orm/pglite";
import { migrate as migratePglite } from "drizzle-orm/pglite/migrator";
import { drizzle as drizzlePostgres } from "drizzle-orm/postgres-js";
import { migrate as migratePostgres } from "drizzle-orm/postgres-js/migrator";
import postgres from "postgres";
import * as schema from "./schema";

export type DB = PgliteDatabase<typeof schema>;

const migrationsFolder = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../drizzle");

/**
 * Opens the database and applies migrations.
 * - DATABASE_URL set → Postgres (e.g. Supabase)
 * - otherwise → embedded PGlite (no install needed; "memory://" for tests)
 */
export async function openDb(opts: { databaseUrl?: string; pgliteDir: string }): Promise<{
  db: DB;
  close: () => Promise<void>;
}> {
  if (opts.databaseUrl) {
    const sql = postgres(opts.databaseUrl, { max: 5, prepare: false });
    const db = drizzlePostgres(sql, { schema });
    await migratePostgres(db, { migrationsFolder });
    // Both drivers expose the same query builder API; we type against one of them.
    return { db: db as unknown as DB, close: () => sql.end() };
  }
  if (opts.pgliteDir !== "memory://") mkdirSync(opts.pgliteDir, { recursive: true });
  const client = new PGlite(opts.pgliteDir === "memory://" ? undefined : opts.pgliteDir);
  const db = drizzlePglite(client, { schema });
  await migratePglite(db, { migrationsFolder });
  return { db, close: () => client.close() };
}
