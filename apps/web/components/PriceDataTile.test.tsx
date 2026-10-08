import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PriceDataSpend } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getPriceDataSpend: vi.fn() };
});

import { getPriceDataSpend } from "@/lib/api";
import { PriceDataTile } from "@/components/PriceDataTile";

const spend = vi.mocked(getPriceDataSpend);
const base: PriceDataSpend = { enabled: true, searches_today: 12, daily_cap: 200, searches_7d: 85, phrases_7d: 40, failed_7d: 0, cost_7d_usd: 0.17 };

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("PriceDataTile", () => {
  it("shows the week's cost, searches and phrases and today's use of the daily limit", async () => {
    spend.mockResolvedValue(base);
    render(<PriceDataTile token="t" />);
    expect(await screen.findByText("$0.17")).toBeTruthy();
    expect(screen.getByText(/85 searches for 40 phrases/)).toBeTruthy();
    expect(screen.getByText(/Today 12 of the 200 a day allowed/)).toBeTruthy();
    expect(screen.getByText("switched on")).toBeTruthy();
    expect(screen.queryByText(/failed/)).toBeNull();
    expect(screen.queryByText(/Close to today/)).toBeNull();
  });

  it("warns near the daily limit, counts failures and says when the kill switch is off", async () => {
    spend.mockResolvedValue({ ...base, enabled: false, searches_today: 170, failed_7d: 3 });
    render(<PriceDataTile token="t" />);
    expect(await screen.findByText(/3 failed/)).toBeTruthy();
    expect(screen.getByText(/Close to today’s limit/)).toBeTruthy();
    expect(screen.getByText(/switched off \(no new searches\)/)).toBeTruthy();
  });

  it("shows nothing when the numbers cannot be loaded", async () => {
    spend.mockRejectedValue(new Error("down"));
    const { container } = render(<PriceDataTile token="t" />);
    await new Promise((r) => setTimeout(r, 20));
    expect(container.textContent).toBe("");
  });
});
