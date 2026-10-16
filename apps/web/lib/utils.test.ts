import { describe, expect, it, vi, afterEach } from "vitest";
import { count, formatAction, formatCurrency, formatNumber, formatPercent, formatRelativeTime, share } from "@/lib/utils";

describe("formatters", () => {
  it("turns an action id into words", () => {
    expect(formatAction("reorder_now")).toBe("reorder now");
    expect(formatAction("")).toBe("");
  });

  it("shows empty numbers as zero rather than NaN", () => {
    expect(formatNumber(null)).toBe("0");
    expect(formatNumber(undefined)).toBe("0");
    expect(formatNumber(Number.NaN)).toBe("0");
    expect(formatNumber(12345.6, { maximumFractionDigits: 0 })).toBe("12,346");
  });

  it("formats money in the given currency and never prints NaN", () => {
    expect(formatCurrency(65.39)).toBe("$65.39");
    expect(formatCurrency(1500, "EUR")).toBe("€1,500.00");
    expect(formatCurrency(null)).toBe("—"); // a missing price is not $0
    expect(formatCurrency(40, "XYZ")).toMatch(/^XYZ\s40\.00$/); // a code Intl has no symbol for (a non-breaking space)
    expect(formatCurrency(40, "dollars")).toBe("40.00 dollars"); // a malformed code does not throw
    expect(formatCurrency(33.99, "AUD")).toBe("A$33.99");
  });

  it("treats both 0.25 and 25 as a percentage and always signs it", () => {
    expect(formatPercent(0.25)).toBe("+25.0%");
    expect(formatPercent(25)).toBe("+25.0%");
    expect(formatPercent(-0.1)).toBe("-10.0%");
    expect(formatPercent(null)).toBe("0%");
  });
});

describe("formatRelativeTime", () => {
  afterEach(() => vi.useRealTimers());

  it("reads naturally at each scale", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-10-05T12:00:00Z"));
    const ago = (ms: number) => new Date(Date.now() - ms).toISOString();
    expect(formatRelativeTime(null)).toBe("Never");
    expect(formatRelativeTime(ago(20_000))).toBe("Just now");
    expect(formatRelativeTime(ago(5 * 60_000))).toBe("5m ago");
    expect(formatRelativeTime(ago(3 * 3_600_000))).toBe("3h ago");
    expect(formatRelativeTime(ago(2 * 86_400_000))).toBe("2d ago");
    expect(formatRelativeTime(ago(30 * 86_400_000))).toBe("Sep 5");
  });

  it("formats a share and a count the same way everywhere", () => {
    expect(share(0.123)).toBe("12%");
    expect(share(-0.2, { signed: true })).toBe("-20%");
    expect(share(0.2, { signed: true })).toBe("+20%");
    expect(share(0, { signed: true })).toBe("+0%");
    expect(share(null)).toBe("—");
    expect(share(undefined, { empty: "n/a" })).toBe("n/a");
    expect(count(12400)).toBe("12,400");
    expect(count(806293.4)).toBe("806,293");
    expect(count(3_100_000)).toBe("3.1M");
    expect(count(null)).toBe("—");
  });
});
