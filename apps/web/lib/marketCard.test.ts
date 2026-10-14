import { describe, expect, it } from "vitest";
import { isLowVolume, LOW_SEARCH_LEVEL, momentumPercent, searchLevel, socialLines } from "@/lib/marketCard";

describe("momentumPercent", () => {
  it("turns the stored fraction into a percent: the real readings of 2026-10-13 showed as 0%", () => {
    expect(momentumPercent(0.4)).toBeCloseTo(40);
    expect(momentumPercent(0.12)).toBeCloseTo(12);
    expect(momentumPercent(-0.018)).toBeCloseTo(-1.8);
    expect(Math.round(momentumPercent(-0.01) ?? 0)).toBe(-1); // "-1%", not "0%"
    expect(momentumPercent(0)).toBe(0);
  });

  it("has nothing to turn when there is no reading", () => {
    expect(momentumPercent(null)).toBeNull();
    expect(momentumPercent(undefined)).toBeNull();
  });
});

describe("socialLines", () => {
  it("is empty for a product with no social reading", () => {
    expect(socialLines(null)).toEqual({ reach: null, growth: null });
    expect(socialLines(undefined)).toEqual({ reach: null, growth: null });
    expect(socialLines({ reach: { views_per_day: null }, momentum: { growth_pct: {} } })).toEqual({ reach: null, growth: null });
  });

  it("gives the views a day, and the fastest growing hashtag", () => {
    const social = { reach: { views_per_day: 12500 }, momentum: { growth_pct: { dog_bed: 12, orthopedic_dog_bed: 40, pet_bed: -5 } } };
    expect(socialLines(social)).toEqual({ reach: 12500, growth: ["orthopedic_dog_bed", 40] });
  });

  it("ignores a growth that is not a number, and keeps a reach of zero as a reading", () => {
    expect(socialLines({ reach: { views_per_day: 0 }, momentum: { growth_pct: { a: Number.NaN, b: Number.POSITIVE_INFINITY } } })).toEqual({ reach: 0, growth: null });
  });
});

describe("how many searches are behind a card", () => {
  it("averages the last 12 weeks of the curve, as the engine's level_12w does", () => {
    const curve = [...Array(14).fill(90), 0, 0, 0, 8, 6, 0, 5, 5, 4, 4, 4, 4]; // 26 weeks; the last 12 sum to 40
    expect(searchLevel(curve)).toBeCloseTo(40 / 12);
  });

  it("uses what there is of a short curve, and says nothing when there is none", () => {
    expect(searchLevel([10, 20])).toBe(15);
    expect(searchLevel([])).toBeNull();
    expect(searchLevel(null)).toBeNull();
    expect(searchLevel(undefined)).toBeNull();
  });

  it("calls under 10 out of 100 too few searches, 10 and over enough, and no reading neither", () => {
    expect(LOW_SEARCH_LEVEL).toBe(10);
    expect(isLowVolume(3.2)).toBe(true); // pour over coffee dripper on 2026-10-13
    expect(isLowVolume(6.9)).toBe(true); // laser cat toy
    expect(isLowVolume(9.99)).toBe(true);
    expect(isLowVolume(10)).toBe(false);
    expect(isLowVolume(14.2)).toBe(false); // dog bed
    expect(isLowVolume(0)).toBe(true);
    expect(isLowVolume(null)).toBe(false);
    expect(isLowVolume(undefined)).toBe(false);
  });
});
