import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getUpside: vi.fn(), setUpsideCost: vi.fn(), resetUpsideCost: vi.fn(), downloadUpsideCsv: vi.fn() };
});

import { downloadUpsideCsv, getUpside, resetUpsideCost, setUpsideCost, type UpsideItem } from "@/lib/api";
import { returnsLine, salesLine, UpsideList, viralityLine } from "@/components/UpsideList";

const item = (over: Partial<UpsideItem> = {}): UpsideItem => ({
  asin: "B000000001", title: "Slow Feeder Dog Bowl", url: "https://www.amazon.com/dp/B000000001", price: 20, chart: "Dog supplies", chart_rank: 5,
  chart_change: 3, new_on_chart: false, phrase: "slow feeder bowl", bought_past_month: 4000, bought_before: 1000, reviews: 170, reviews_per_day: 10,
  social_growth_pct: { tiktok: 12.5 }, views_per_day: 806293, creator_mentions: null, mentioned_by: [], supplier_cost: 6, cost_is_default: true, referral_fee: 3, fulfilment_fee: 5.5,
  unit_margin: 5.5, monthly_upside: 22000, sales_speed: 92, virality: 80, returns: 96, score: 89, parts_used: 3, ...over,
});

afterEach(() => vi.clearAllMocks());

describe("the evidence lines", () => {
  it("say what each part rests on", () => {
    expect(salesLine(item())).toBe("4,000 bought last month, up from 1,000 · +10 reviews a day · #5 in Dog supplies, up 3 places");
    expect(salesLine(item({ bought_before: 4000, chart_change: null, new_on_chart: true, reviews_per_day: 0 }))).toBe("4,000 bought last month, same as 4,000 · #5 in Dog supplies, new on the chart");
    expect(salesLine(item({ bought_past_month: null, chart_rank: null, reviews_per_day: null }))).toBe("No sales figures yet");
    expect(viralityLine(item())).toBe("TikTok posts +12.5% a week · 806,293 video views a day");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null }))).toBe("No social reading yet (counted as average)");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null, creator_mentions: 2, mentioned_by: ["ana", "ben"] }))).toBe("posted by 2 tracked creators (@ana, @ben)");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null, creator_mentions: 1, mentioned_by: ["ana"] }))).toBe("posted by 1 tracked creator (@ana)");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null, creator_mentions: 0 }))).toBe("No social reading yet (counted as average)");
    expect(returnsLine(item())).toBe("$20.00 − $3.00 referral − $5.50 fulfilment − $6.00 supplier = $5.50 a unit × 4,000 = about $22,000.00 a month");
    expect(returnsLine(item({ monthly_upside: null }))).toMatch(/monthly sales unknown/);
    expect(returnsLine(item({ price: null, unit_margin: null }))).toBe("No price yet");
  });
});

describe("UpsideList", () => {
  it("shows each product with its score, three parts and the 'not yet checked' label, and offers the spreadsheet", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 1, items: [item({ virality: null })] });
    vi.mocked(downloadUpsideCsv).mockResolvedValue(undefined);
    render(<UpsideList token="t" />);
    expect(await screen.findByText("Slow Feeder Dog Bowl")).toBeTruthy();
    expect(screen.getByText("89")).toBeTruthy();
    expect(screen.getByText("not yet checked")).toBeTruthy();
    expect(screen.getByText("no data")).toBeTruthy(); // virality
    expect(screen.getByText(/Products selling in Pet Supplies/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Download spreadsheet/ }));
    await waitFor(() => expect(downloadUpsideCsv).toHaveBeenCalledWith("t"));
  });

  it("saves a typed supplier cost and reloads, and can go back to the 30% assumption", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 1, items: [item()] });
    vi.mocked(setUpsideCost).mockResolvedValue(undefined);
    render(<UpsideList token="t" />);
    const input = await screen.findByLabelText("Supplier cost for Slow Feeder Dog Bowl");
    fireEvent.change(input, { target: { value: "2.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(setUpsideCost).toHaveBeenCalledWith("t", "B000000001", 2.5));
    await waitFor(() => expect(getUpside).toHaveBeenCalledTimes(2));

    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 1, items: [item({ cost_is_default: false, supplier_cost: 2.5 })] });
    vi.mocked(resetUpsideCost).mockResolvedValue(undefined);
    render(<UpsideList token="u" />);
    fireEvent.click(await screen.findByRole("button", { name: "use 30% again" }));
    await waitFor(() => expect(resetUpsideCost).toHaveBeenCalledWith("u", "B000000001"));
  });

  it("explains an empty list: no industries chosen, or nothing collected yet", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: [], candidates: 0, items: [] });
    const { unmount } = render(<UpsideList token="t" />);
    expect(await screen.findByText(/Choose your industries/)).toBeTruthy();
    unmount();
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 0, items: [] });
    render(<UpsideList token="t" />);
    expect(await screen.findByText(/No market products collected for your industries yet/)).toBeTruthy();
  });
});
