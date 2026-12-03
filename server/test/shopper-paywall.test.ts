import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { setup } from "./helpers";

const KEY = "test-internal-key";

describe("shopper paywall (/internal/entitlements/check)", () => {
  let t: Awaited<ReturnType<typeof setup>>;
  const prev = process.env.ADS_INTERNAL_KEY;
  beforeAll(async () => {
    process.env.ADS_INTERNAL_KEY = KEY;
    t = await setup();
  });
  afterAll(() => {
    if (prev === undefined) delete process.env.ADS_INTERNAL_KEY;
    else process.env.ADS_INTERNAL_KEY = prev;
  });

  const check = (active: number, key = KEY) =>
    t.api("POST", "/internal/entitlements/check", {
      headers: { "x-internal-key": key },
      body: { user_ref: 42, name: "Demo", active_projects: active },
    });

  it("rejects a wrong internal key", async () => {
    expect((await check(0, "nope")).status).toBe(403);
  });

  it("allows Basic under the limit", async () => {
    const r = await check(2);
    expect(r.status).toBe(200);
    expect(r.body.ok).toBe(true);
  });

  it("returns a Plus checkout with a trial when Basic is full, then allows after payment", async () => {
    const r = await check(3);
    expect(r.body.ok).toBe(false);
    expect(r.body.limit).toBe(3);
    expect(r.body.trial_days).toBe(7);
    expect(r.body.checkout_url).toBeTruthy();
    expect(r.body.short_url).toContain("/c/");
    const checkoutId = [...t.fake.checkouts.keys()].at(-1)!;
    await t.pay(checkoutId);
    const after = await check(3);
    expect(after.body.ok).toBe(true);
    expect(after.body.plan).toBe("plus");
  });
});
