import { describe, expect, it } from "vitest";
import type { AccuracyRecord } from "@/lib/api";
import { recordLine } from "@/components/AccuracyRecordCard";

const record = (over: Partial<AccuracyRecord> = {}): AccuracyRecord => ({
  ready: true, weeks: 9, clients: 3, judged: 40, right_sized: 31, too_little: 5, too_much: 4, unclear: 6, min_weeks: 8, min_judged: 30,
  tolerance_pct: 20, pct_right: 0.775, forecast_wmape: 0.2, naive_wmape: 0.3, improvement_pct: 33, ...over,
});

describe("the accuracy record line", () => {
  it("states the record once ready and how far it still is otherwise", () => {
    expect(recordLine(record())).toBe("31 of 40 restock quantities were about right (within 20% of the need), over 9 weeks and 3 clients.");
    expect(recordLine(record({ ready: false, weeks: 3, judged: 12, pct_right: null }))).toBe("Not enough data yet: 3 of 8 weeks and 12 of 30 judged orders so far.");
  });
});
