import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AdminAlert } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listAdminAlerts: vi.fn(), acknowledgeAdminAlert: vi.fn(), acknowledgeAllAdminAlerts: vi.fn() };
});

import { ApiError, acknowledgeAdminAlert, acknowledgeAllAdminAlerts, listAdminAlerts } from "@/lib/api";
import { BatchAlerts } from "@/components/BatchAlerts";

const list = vi.mocked(listAdminAlerts);
const ack = vi.mocked(acknowledgeAdminAlert);
const ackAll = vi.mocked(acknowledgeAllAdminAlerts);
const now = new Date().toISOString();
const alert = (over: Partial<AdminAlert> = {}): AdminAlert => ({
  id: "a1", kind: "job_failed", job_name: "collect_google_trends", message: "ValueError: the feed was empty", count: 3, first_seen_at: now, last_seen_at: now,
  emailed: true, state: "open", details: null, ...over,
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("BatchAlerts", () => {
  it("says so when every batch job is running as expected", async () => {
    list.mockResolvedValue({ open: [], recent: [] });
    render(<BatchAlerts token="t" />);
    expect(await screen.findByText(/No open alerts: every batch job is running as expected/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Acknowledge/ })).toBeNull();
  });

  it("lists each open alert with its kind, job, message, how many runs and whether it was emailed, and acknowledges one", async () => {
    list.mockResolvedValueOnce({ open: [alert(), alert({ id: "a2", kind: "paid_skipped", job_name: "collect_amazon_snapshots", message: "the daily Amazon search budget is used up", count: 1, emailed: false })], recent: [] });
    list.mockResolvedValueOnce({ open: [alert({ id: "a2", kind: "paid_skipped", job_name: "collect_amazon_snapshots", message: "the daily Amazon search budget is used up", count: 1, emailed: false })], recent: [] });
    ack.mockResolvedValue(alert({ state: "acknowledged" }));
    render(<BatchAlerts token="t" />);
    expect(await screen.findByText("Job failed")).toBeTruthy();
    expect(screen.getByText("collect_google_trends")).toBeTruthy();
    expect(screen.getByText("ValueError: the feed was empty")).toBeTruthy();
    expect(screen.getByText("3 runs")).toBeTruthy();
    expect(screen.getByText("Paid call skipped")).toBeTruthy();
    expect(screen.getByText("not emailed")).toBeTruthy();
    const first = screen.getByText("collect_google_trends").closest("li") as HTMLElement;
    fireEvent.click(within(first).getByRole("button", { name: /Acknowledge/ }));
    await waitFor(() => expect(ack).toHaveBeenCalledWith("t", "a1"));
    await waitFor(() => expect(screen.queryByText("collect_google_trends")).toBeNull()); // the list is reloaded
    expect(screen.getByText("collect_amazon_snapshots")).toBeTruthy();
  });

  it("offers Acknowledge all only when there is more than one", async () => {
    list.mockResolvedValueOnce({ open: [alert()], recent: [] });
    render(<BatchAlerts token="t" />);
    await screen.findByText("Job failed");
    expect(screen.queryByRole("button", { name: "Acknowledge all" })).toBeNull();
    cleanup();

    list.mockResolvedValueOnce({ open: [alert(), alert({ id: "a2", job_name: "classify_news" })], recent: [] });
    list.mockResolvedValueOnce({ open: [], recent: [] });
    ackAll.mockResolvedValue({ acknowledged: 2 });
    render(<BatchAlerts token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Acknowledge all" }));
    await waitFor(() => expect(ackAll).toHaveBeenCalledWith("t"));
    expect(await screen.findByText(/No open alerts/)).toBeTruthy();
  });

  it("keeps the last week, including the daily summary, behind a fold", async () => {
    list.mockResolvedValue({
      open: [],
      recent: [
        alert({ id: "s1", kind: "daily_summary", job_name: null, message: "Last 24 hours: 312 job runs, 0 failed, $0.31 paid by the collectors and refreshes.", state: "info" }),
        alert({ id: "r1", kind: "job_missed", job_name: "collect_news", message: "collect_news runs every 6 hours but has not run for 20 hours.", state: "resolved" }),
      ],
    });
    render(<BatchAlerts token="t" />);
    expect(await screen.findByText("Last 7 days (2)")).toBeTruthy();
    expect(screen.getByText(/312 job runs, 0 failed, \$0.31/)).toBeTruthy();
    expect(screen.getByText(/closed itself/)).toBeTruthy();
    expect(screen.getByText("Daily summary")).toBeTruthy();
  });

  it("shows the server's message when the alerts cannot be loaded or changed", async () => {
    list.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<BatchAlerts token="t" />);
    expect(await screen.findByText("Forbidden")).toBeTruthy();
    cleanup();

    list.mockResolvedValue({ open: [alert()], recent: [] });
    ack.mockRejectedValue(new ApiError(500, "Could not save"));
    render(<BatchAlerts token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: /Acknowledge/ }));
    expect(await screen.findByText("Could not save")).toBeTruthy();
    expect(screen.getByText("collect_google_trends")).toBeTruthy(); // still listed
  });
});
