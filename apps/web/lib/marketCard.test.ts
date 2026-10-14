import { describe, expect, it } from "vitest";
import { momentumPercent, socialLines } from "@/lib/marketCard";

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
