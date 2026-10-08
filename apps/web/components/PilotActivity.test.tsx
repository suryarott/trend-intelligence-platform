import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AdminPilotActivityRow } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getPilotActivity: vi.fn() };
});

import { getPilotActivity } from "@/lib/api";
import { PilotActivity } from "@/components/PilotActivity";

const activity = vi.mocked(getPilotActivity);
const now = new Date().toISOString();
const row = (over: Partial<AdminPilotActivityRow> = {}): AdminPilotActivityRow => ({
  organization_id: "o1", organization_name: "Prime Footwear", joined_at: now, products: 13, first_value_minutes: 8.5, analysis_runs: 2, followed_prices: 6,
  price_changes: 3, demand_signals: 1, actions: 5, last_activity_at: now, ...over,
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("PilotActivity", () => {
  it("shows each client's products, time to first analysis, runs, followed prices, changes found, what they did and when", async () => {
    activity.mockResolvedValue({ window_days: 14, organizations: [row()] });
    render(<PilotActivity token="t" days={14} />);
    expect(await screen.findByText("Prime Footwear")).toBeTruthy();
    expect(activity).toHaveBeenCalledWith("t", 14);
    expect(screen.getByText("WHAT EACH CLIENT DID, LAST 14 DAYS")).toBeTruthy();
    expect(screen.getByText("9 min")).toBeTruthy();
    expect(screen.getByText("3 price changes, 1 demand signal")).toBeTruthy();
    expect(screen.getByText("Just now")).toBeTruthy();
    expect(screen.getByText(/Logging in or looking at a page leaves no record/)).toBeTruthy();
  });

  it("says what is missing instead of a number: no finished analysis, nothing done yet", async () => {
    activity.mockResolvedValue({ window_days: 7, organizations: [row({ first_value_minutes: null, actions: 0, last_activity_at: null, analysis_runs: 0 })] });
    render(<PilotActivity token="t" days={7} />);
    expect(await screen.findByText("no analysis finished")).toBeTruthy();
    expect(screen.getByText("never")).toBeTruthy();
  });

  it("writes a long first analysis in hours or days", async () => {
    activity.mockResolvedValue({ window_days: 14, organizations: [row({ organization_id: "a", organization_name: "A", first_value_minutes: 300 }), row({ organization_id: "b", organization_name: "B", first_value_minutes: 60 * 24 * 5 })] });
    render(<PilotActivity token="t" days={14} />);
    expect(await screen.findByText("5.0 h")).toBeTruthy();
    expect(screen.getByText("5 days")).toBeTruthy();
  });

  it("handles no clients and a failed load", async () => {
    activity.mockResolvedValueOnce({ window_days: 14, organizations: [] });
    const { rerender } = render(<PilotActivity token="t" days={14} />);
    expect(await screen.findByText("No client organizations yet.")).toBeTruthy();
    activity.mockRejectedValueOnce(new Error("down"));
    rerender(<PilotActivity token="u" days={14} />);
    expect(await screen.findByText("Could not load what the clients did.")).toBeTruthy();
  });
});
