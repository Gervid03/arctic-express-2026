/**
 * Contract with Part 2 (price data via Keenable live reads + Time Machine).
 * Part 2 implements:
 *   POST {TRACKER_URL}/history  { url, days }       → { snapshots: PriceSnapshotInput[] }
 *   POST {TRACKER_URL}/recheck  { items: [{id,url}] } → { results: RecheckResult[] }
 * Scheduling, storage, alerts and callbacks live in this server (services/tracking.ts).
 */

export interface PriceSnapshotInput {
  price_cents: number;
  currency: string;
  captured_at: string;
  source: "live" | "time_machine";
  source_url?: string;
}

export interface RecheckResult {
  id: string;
  price_cents: number | null;
  currency: string;
  in_stock?: boolean;
  captured_at: string;
  source_url?: string;
}

export interface PriceTracker {
  history(url: string, days: number): Promise<PriceSnapshotInput[]>;
  recheck(items: { id: string; url: string; last_price_cents: number | null; currency: string | null }[]): Promise<RecheckResult[]>;
}

export class HttpTracker implements PriceTracker {
  constructor(private baseUrl: string) {}
  private async post<T>(path: string, body: unknown): Promise<T> {
    const res = await fetch(`${this.baseUrl.replace(/\/$/, "")}${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`tracker responded ${res.status}: ${await res.text()}`);
    return (await res.json()) as T;
  }
  async history(url: string, days: number) {
    return (await this.post<{ snapshots: PriceSnapshotInput[] }>("/history", { url, days })).snapshots;
  }
  async recheck(items: { id: string; url: string }[]) {
    return (await this.post<{ results: RecheckResult[] }>("/recheck", { items: items.map(({ id, url }) => ({ id, url })) })).results;
  }
}

/** Deterministic pseudo-random from a string seed. */
function seeded(seed: string) {
  let h = 2166136261;
  for (const ch of seed) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967296;
  };
}

/**
 * Stub: synthesizes a plausible weekly price history and, on recheck,
 * drops the price of roughly one item in three so alerts can be demoed.
 */
export class StubTracker implements PriceTracker {
  /** Set by tests/demo to force a specific drop. */
  forceDropPercent: number | null = null;

  async history(url: string, days: number): Promise<PriceSnapshotInput[]> {
    const rnd = seeded(url);
    const base = 5000 + Math.floor(rnd() * 20000);
    const points: PriceSnapshotInput[] = [];
    for (let d = days; d >= 7; d -= 7) {
      const sale = rnd() < 0.15 ? 0.75 : 1; // occasional sales
      const drift = 1 + (rnd() - 0.5) * 0.12;
      points.push({
        price_cents: Math.round((base * drift * sale) / 100) * 100,
        currency: "EUR",
        captured_at: new Date(Date.now() - d * 86400_000).toISOString(),
        source: "time_machine",
        source_url: `https://web.archive.org/web/${d}d/${url}`,
      });
    }
    return points;
  }

  async recheck(items: { id: string; url: string; last_price_cents: number | null; currency: string | null }[]) {
    return items.map((item) => {
      const last = item.last_price_cents;
      let price = last;
      if (last !== null) {
        const drop = this.forceDropPercent ?? (Math.random() < 0.33 ? 8 + Math.floor(Math.random() * 10) : 0);
        price = Math.round((last * (100 - drop)) / 100 / 100) * 100;
      }
      return {
        id: item.id,
        price_cents: price,
        currency: item.currency ?? "EUR",
        in_stock: true,
        captured_at: new Date().toISOString(),
        source_url: item.url,
      };
    });
  }
}
