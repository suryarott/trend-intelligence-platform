import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AdminSource } from "@/lib/api";
import { describeSource, formatErrorRate, sourceInfo, summarizeSources } from "@/lib/sources";

const base: AdminSource = {
  id: "1", name: "google_trends", category: "search", status: "UP", enabled: true,
  last_success_at: "2026-10-05T10:00:00Z", error_rate: 0, consecutive_failures: 0, legal_basis: null, toggleable: true,
};

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-10-05T12:00:00Z"));
});
afterEach(() => vi.useRealTimers());

describe("describeSource", () => {
  it("reports a healthy source as collecting, with when its last data arrived", () => {
    expect(describeSource(base)).toMatchObject({ state: "collecting", label: "Collecting", variant: "emerald", line: "Working. Last data 2h ago." });
  });

  it("reports a switched-off source as paused, never as failing, whatever its counters say", () => {
    const paused = describeSource({ ...base, enabled: false, status: "DISABLED", consecutive_failures: 3 });
    expect(paused).toMatchObject({ state: "paused", label: "Paused", variant: "neutral" });
    expect(paused.line).toBe("Switched off. No data is being collected.");
  });

  it("reports repeated failures plainly, with the last good data", () => {
    expect(describeSource({ ...base, consecutive_failures: 4, status: "DOWN" })).toMatchObject({
      state: "failing", label: "Failing", variant: "rose", line: "Failed 4 times in a row. Last good data 2h ago.",
    });
    expect(describeSource({ ...base, consecutive_failures: 1 }).line).toBe("Failed on its last run. Last good data 2h ago.");
    expect(describeSource({ ...base, consecutive_failures: 2, last_success_at: null }).line).toBe("Failed 2 times in a row. It has never collected data.");
  });

  it("calls a source that is on but has never delivered 'waiting for data'", () => {
    expect(describeSource({ ...base, status: "STUB", last_success_at: null })).toMatchObject({ state: "waiting", variant: "amber" });
    expect(describeSource({ ...base, last_success_at: null }).state).toBe("waiting");
  });
});

describe("summarizeSources", () => {
  it("counts each state, problems first, and leaves out states with nothing in them", () => {
    const sources: AdminSource[] = [
      base,
      { ...base, id: "2", consecutive_failures: 2 },
      { ...base, id: "3", enabled: false, status: "DISABLED" },
      { ...base, id: "4", enabled: false, status: "DISABLED" },
    ];
    expect(summarizeSources(sources)).toEqual([
      { state: "failing", count: 1 },
      { state: "collecting", count: 1 },
      { state: "paused", count: 2 },
    ]);
    expect(summarizeSources([])).toEqual([]);
  });
});

describe("labels and rates", () => {
  it("shows plain names, and a readable fallback for a source it does not know", () => {
    expect(sourceInfo("apify_tiktok").label).toBe("TikTok");
    expect(sourceInfo("dataforseo_keywords").label).toBe("Search volume");
    expect(sourceInfo("some_new_source").label).toBe("Some new source");
  });

  it("shows an error rate as a plain percentage without a plus sign", () => {
    expect(formatErrorRate(0)).toBe("0%");
    expect(formatErrorRate(0.125)).toBe("13%");
    expect(formatErrorRate(null)).toBe("no runs yet");
  });
});
