import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AdminAskReport } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getAdminAsk: vi.fn() };
});

import { ApiError, getAdminAsk } from "@/lib/api";
import { AdminAsk } from "@/components/AdminAsk";

const get = vi.mocked(getAdminAsk);

const report = (over: Partial<AdminAskReport> = {}): AdminAskReport => ({
  window_days: 7, questions: 4, answered: 2, not_enough_data: 1, no_answer: 1, limit_reached: 0, unavailable: 0,
  refusal_rate: 0.5, rated: 2, thumbs_down: 1, thumbs_down_rate: 0.5, p95_latency_ms: 3000,
  recent: [
    { created_at: "2026-12-12T01:00:00Z", organization_name: "Pet Shop", question: "what is rising in pet supplies", status: "answered",
      helpful: false, latency_ms: 3000, answer: "Dog toys rose to number 1." },
    { created_at: "2026-12-11T01:00:00Z", organization_name: "Saree House", question: "matcha whisk", status: "not_enough_data",
      helpful: null, latency_ms: 90, answer: null },
  ],
  ...over,
});

afterEach(() => vi.clearAllMocks());

describe("AdminAsk", () => {
  it("shows the counts, the rates and the recent questions with their rating", async () => {
    get.mockResolvedValue(report());
    render(<AdminAsk token="t" />);

    expect(await screen.findByText("what is rising in pet supplies")).toBeTruthy();
    expect(get).toHaveBeenCalledWith("t", 7);
    expect(screen.getByText("4 questions")).toBeTruthy();
    expect(screen.getByText("50% refused")).toBeTruthy();
    expect(screen.getByText("1 of 2 rated down")).toBeTruthy();
    expect(screen.getByText("Dog toys rose to number 1.")).toBeTruthy();
    expect(screen.getByText("Pet Shop")).toBeTruthy();
    expect(screen.getByText("Not enough data")).toBeTruthy();
    expect(screen.getByLabelText("Rated down")).toBeTruthy();
  });

  it("says when nobody has asked yet", async () => {
    get.mockResolvedValue(report({ questions: 0, answered: 0, not_enough_data: 0, no_answer: 0, refusal_rate: null, rated: 0,
      thumbs_down: 0, thumbs_down_rate: null, p95_latency_ms: null, recent: [] }));
    render(<AdminAsk token="t" />);

    expect(await screen.findByText(/No questions in the last 7 days/)).toBeTruthy();
  });

  it("shows the API's own error", async () => {
    get.mockRejectedValue(new ApiError(403, "Not allowed"));
    render(<AdminAsk token="t" />);

    expect(await screen.findByText("Not allowed")).toBeTruthy();
  });
});
