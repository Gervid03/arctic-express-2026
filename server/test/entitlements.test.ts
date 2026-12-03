import { describe, expect, it } from "vitest";
import { PLAN_INFO, fitsSlots, freeSlots, maxTier, upgradeCost } from "../src/domain/entitlements";

describe("slots", () => {
  const pro = PLAN_INFO.pro.slots;
  const plus = PLAN_INFO.plus.slots;
  const free = PLAN_INFO.free.slots;

  it("counts per tier with unlimited scout on paid plans", () => {
    expect(freeSlots(plus, [])).toEqual({ scout: null, hunter: 3, concierge: 0 });
    expect(freeSlots(free, ["scout", "scout"])).toEqual({ scout: 1, hunter: 0, concierge: 0 });
  });

  it("lets a higher slot host a lower tier", () => {
    // Pro: 10 hunter + 3 concierge. With 10 hunters in use, an 11th hunter fits in a concierge slot.
    const tenHunters = Array(10).fill("hunter");
    expect(fitsSlots(pro, [...tenHunters, "hunter"])).toBe(true);
    expect(freeSlots(pro, tenHunters)).toEqual({ scout: null, hunter: 3, concierge: 3 });
    // ...but then only 2 concierge remain.
    expect(freeSlots(pro, [...tenHunters, "hunter"]).concierge).toBe(2);
    expect(fitsSlots(pro, [...tenHunters, "hunter", "concierge", "concierge", "concierge"])).toBe(false);
  });

  it("rejects tiers the plan has no slots for", () => {
    expect(fitsSlots(plus, ["concierge"])).toBe(false);
    expect(fitsSlots(free, ["hunter"])).toBe(false);
  });
});

describe("prices", () => {
  it("charges only the difference on upgrade", () => {
    expect(upgradeCost(null, "hunter")).toBe(20);
    expect(upgradeCost("hunter", "concierge")).toBe(30);
    expect(upgradeCost(null, "concierge", 90)).toBe(100);
    expect(upgradeCost("concierge", "hunter")).toBe(0);
  });
  it("picks the higher tier", () => {
    expect(maxTier("scout", "hunter", null)).toBe("hunter");
    expect(maxTier(null, null)).toBe(null);
  });
});
