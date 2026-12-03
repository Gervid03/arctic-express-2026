import { describe, expect, it } from "vitest";
import type { Offer, Project, Seller } from "../src/db/schema";
import { evaluateAd } from "../src/domain/ad-matching";

const seller = { id: "sel_1", name: "Fjell Outlet" } as Seller;

function offer(attributes: Record<string, unknown>, patch: Partial<Offer> = {}) {
  return {
    id: "off_1",
    category: "jacket",
    priceCents: 11_900,
    verifiedPriceCents: null,
    verificationStatus: "unverified",
    discountNote: null,
    attributes,
    ...patch,
  } as Offer;
}

function project(conditions: Project["conditions"]) {
  return { id: "prj_1", category: "jacket", conditions } as Project;
}

describe("agentic sponsored-offer matching", () => {
  it("rejects missing hard facts and explicit avoid rules", () => {
    expect(evaluateAd(offer({ warmth: "medium" }), seller, project({ hard: { warmth: "arctic" }, soft: {} })).violated).toContain("warmth");
    expect(evaluateAd(offer({ warmth: "arctic", fast_fashion: true }), seller, project({ hard: { warmth: "arctic" }, soft: {}, avoid: ["fast_fashion"] })).violated).toContain(
      "avoid:fast_fashion",
    );
  });

  it("uses weighted soft preferences and intent priorities in an explainable score", () => {
    const result = evaluateAd(
      offer({ warmth: "arctic", color: "blue", waterproof: false }),
      seller,
      project({
        hard: { max_price_cents: 15_000, warmth: "arctic" },
        soft: { color: { value: "blue", weight: 3 }, waterproof: { value: true, weight: 1 } },
        intent: { priority: ["warmth", "price_cents"] },
      }),
    );
    expect(result.eligible).toBe(true);
    expect(result.score).toBe(0.775);
    expect(result.matched).toEqual(expect.arrayContaining(["max_price_cents", "warmth", "color", "price_cents"]));
    expect(result.notMatched).toContain("waterproof");
    expect(result.reason).toContain("does not match waterproof");
  });

  it("honors project-level verification and seller controls", () => {
    const controlled = project({ hard: {}, soft: {}, ad_preferences: { only_verified: true, blocked_sellers: ["Another shop"] } });
    expect(evaluateAd(offer({}), seller, controlled).violated).toContain("not_verified");
    expect(evaluateAd(offer({}, { verificationStatus: "verified" }), seller, controlled).eligible).toBe(true);
    const blocked = project({ hard: {}, soft: {}, ad_preferences: { blocked_sellers: ["Fjell Outlet"] } });
    expect(evaluateAd(offer({}), seller, blocked).violated).toContain("blocked_seller");
  });
});
