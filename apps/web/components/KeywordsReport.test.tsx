import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getKeywords: vi.fn(), getListingGaps: vi.fn(), writeListingCopy: vi.fn() };
});

import { ApiError, getKeywords, getListingGaps, writeListingCopy, type KeywordGap, type KeywordRow, type Keywords, type ListingCopy, type ListingGaps, type ListingRank } from "@/lib/api";
import { change, clicksLine, copyText, KeywordsReport, rankLine } from "@/components/KeywordsReport";
import { evidenceLine } from "@/components/ListingGaps";

const row = (over: Partial<KeywordRow> = {}): KeywordRow => ({
  keyword: "orthopedic dog bed", marketplace: "google", search_volume: 40500, monthly: [30000, 40500], change_pct: 50, change_basis: "3 months",
  intent: "transactional", difficulty: 18, cpc: 3.43, clicks: 38, impressions: 503, ctr_pct: 7.6, surging: true, ...over,
});

const rank = (over: Partial<ListingRank> = {}): ListingRank => ({
  product_id: "p1", product: "Orthopedic Dog Bed", asin: "B0DOGBED01", captured_on: "2026-10-20", rank: 8, depth: 54, before_on: "2026-09-22", rank_before: 30, change: 22, ...over,
});

const keywords = (over: Partial<Keywords> = {}): Keywords => ({
  tracked: 2, checked: 1,
  surging: [{ ...row(), phrase: "dog bed" }],
  phrases: [
    { phrase: "dog bed", kind: "product", products: ["Orthopedic Dog Bed"], product_ids: ["p1"], captured_on: "2026-10-19",
      google: [row({ keyword: "dog bed", search_volume: 110000, change_pct: 22, surging: true }), row({ keyword: "cooled dog bed", search_volume: 12100, change_pct: -55, surging: false, clicks: null, impressions: null, ctr_pct: null })],
      amazon: [row({ keyword: "dog beds for large dogs", marketplace: "amazon", search_volume: 7180, change_pct: null, change_basis: null, intent: null, difficulty: null, cpc: null, surging: false })],
      ranks: [rank()] },
    { phrase: "air fryer", kind: "idea", products: ["Air fryer idea"], product_ids: ["p2"], captured_on: null, google: [], amazon: [], ranks: [] },
  ],
  ...over,
});

const copy: ListingCopy = { product: "Orthopedic Dog Bed", keywords: ["dog bed", "orthopedic dog bed"], title: "Orthopedic Dog Bed with Washable Cover",
  bullets: ["Memory foam", "Washable", "Non-slip", "Large", "Supportive"], description: "A soft bed.", faqs: [{ question: "Is it washable?", answer: "Yes, the cover is." }] };

afterEach(() => vi.clearAllMocks());

describe("the lines", () => {
  it("say change and clicks plainly", () => {
    expect(change(row())).toBe("+50%");
    expect(change(row({ change_pct: -55.4 }))).toBe("-55%");
    expect(change(row({ change_pct: null }))).toBe("—");
    expect(clicksLine(row())).toBe("38 clicks · 7.6% of 503 ad views");
    expect(clicksLine(row({ ctr_pct: null }))).toBe("38 clicks");
    expect(clicksLine(row({ clicks: null }))).toBe("—");
    expect(clicksLine(row({ clicks: 1, impressions: 9, ctr_pct: 11.1 }))).toBe("1 click · 11.1% of 9 ad views");
    expect(copyText(copy)).toBe("Title: Orthopedic Dog Bed with Washable Cover\n\nBullets:\n- Memory foam\n- Washable\n- Non-slip\n- Large\n- Supportive\n\nDescription:\nA soft bed.\n\nFAQs:\nQ: Is it washable?\nA: Yes, the cover is.");
  });
});

describe("ranks", () => {
  it("say where the listing is, how it moved, and never call a missing listing rank 0", () => {
    expect(rankLine(rank())).toBe("#8 on Amazon, up 22 since 2026-09-22");
    expect(rankLine(rank({ rank: 40, change: -10, rank_before: 30 }))).toBe("#40 on Amazon, down 10 since 2026-09-22");
    expect(rankLine(rank({ change: 0 }))).toBe("#8 on Amazon, same as 2026-09-22");
    expect(rankLine(rank({ rank_before: null, change: null, before_on: null }))).toBe("#8 on Amazon");
    expect(rankLine(rank({ rank: null, change: null }))).toBe("Not in the top 54 on Amazon");
  });

  it("shows the client's listings on the phrase card", async () => {
    vi.mocked(getKeywords).mockResolvedValue(keywords());
    render(<KeywordsReport token="t" />);
    expect(await screen.findByText("#8 on Amazon, up 22 since 2026-09-22")).toBeTruthy();
    expect(screen.getByText("B0DOGBED01")).toBeTruthy();
  });
});

describe("KeywordsReport", () => {
  it("shows the surging keywords and each phrase's Google and Amazon keywords, and says when a phrase has no data yet", async () => {
    vi.mocked(getKeywords).mockResolvedValue(keywords());
    render(<KeywordsReport token="t" />);
    expect(await screen.findByText("Surging keywords")).toBeTruthy();
    expect(screen.getByText(/Checked 1 of your 2 search phrases/)).toBeTruthy();
    expect(screen.getAllByText("orthopedic dog bed")).toHaveLength(1); // in the surging table
    expect(screen.getByText("110,000")).toBeTruthy();
    expect(screen.getByText("-55%")).toBeTruthy();
    expect(screen.getByText("dog beds for large dogs")).toBeTruthy();
    expect(screen.getByText("7,180")).toBeTruthy();
    expect(screen.getByText("market idea")).toBeTruthy();
    expect(screen.getByText(/No keyword data yet: it arrives with the weekly keyword refresh/)).toBeTruthy();
    expect(screen.getAllByText("Write listing copy")).toHaveLength(1); // only the product phrase with data
    expect(getKeywords).toHaveBeenCalledWith("t");
  });

  it("writes listing copy for a product and shows it, or says why it could not", async () => {
    vi.mocked(getKeywords).mockResolvedValue(keywords());
    vi.mocked(writeListingCopy).mockResolvedValueOnce(copy).mockRejectedValueOnce(new ApiError(503, "Service Unavailable")).mockRejectedValueOnce(new ApiError(409, "No keyword data for this product yet"));
    render(<KeywordsReport token="t" />);
    fireEvent.click(await screen.findByText("Write listing copy"));
    expect(await screen.findByText("Orthopedic Dog Bed with Washable Cover")).toBeTruthy();
    expect(screen.getByText("Is it washable?")).toBeTruthy();
    expect(screen.getByText(/Check every claim before you publish it/)).toBeTruthy();
    expect(writeListingCopy).toHaveBeenCalledWith("t", "p1", []);
    fireEvent.click(screen.getByText("Write listing copy"));
    expect(screen.getByText("Writing… this can take up to a minute.")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("The listing writer is busy or unavailable right now; try again in a minute.")).toBeTruthy()); // a server error, in plain words
    fireEvent.click(screen.getByText("Write listing copy"));
    await waitFor(() => expect(screen.getByText("No keyword data for this product yet")).toBeTruthy()); // the API's own reason for a refusal
  });

  it("explains an empty page and a page with nothing surging", async () => {
    vi.mocked(getKeywords).mockResolvedValue(keywords({ tracked: 0, phrases: [], surging: [] }));
    const { unmount } = render(<KeywordsReport token="t" />);
    expect(await screen.findByText(/Add products to your catalog/)).toBeTruthy();
    unmount();
    vi.mocked(getKeywords).mockResolvedValue(keywords({ surging: [] }));
    render(<KeywordsReport token="t" />);
    expect(await screen.findByText("No keyword is surging right now.")).toBeTruthy();
  });
});

const gap = (over: Partial<KeywordGap> = {}): KeywordGap => ({
  term: "orthopedic dog bed", missing: ["orthopedic"], sources: ["top_listings", "google", "related"], in_top_listings: 7, search_volume: 12400, change_pct: 35,
  in_description: false, ...over,
});

const gaps: ListingGaps = {
  product: "Orthopedic Dog Bed", asin: "B0DOGBED01", title: "Dog Bed Large", title_source: "amazon",
  phrases: [
    { phrase: "dog bed", tracked: false, captured_on: "2026-11-24", top_listings: 10, covered: ["dog bed"],
      gaps: [gap(), gap({ term: "memory foam", missing: ["memory", "foam"], sources: ["top_listings"], search_volume: null, change_pct: null, in_top_listings: 5, in_description: true })] },
    { phrase: "cork mat", tracked: true, captured_on: null, top_listings: 0, covered: [], gaps: [] },
  ],
};

describe("missing keywords", () => {
  it("say the evidence for a term in one line", () => {
    expect(evidenceLine(gap(), 10)).toBe("in 7 of the top 10 listings · 12,400 searches a month · +35% · Amazon suggests it");
    expect(evidenceLine(gap({ in_top_listings: null, sources: ["amazon"], change_pct: -12, in_description: true }), 10)).toBe("12,400 searches a month · -12% · already in your description");
  });

  it("finds the missing keywords and drafts a title with the picked ones", async () => {
    vi.mocked(getKeywords).mockResolvedValue(keywords());
    vi.mocked(getListingGaps).mockResolvedValue(gaps);
    vi.mocked(writeListingCopy).mockResolvedValue(copy);
    render(<KeywordsReport token="t" />);
    fireEvent.click(await screen.findByText("Find missing keywords"));
    expect(await screen.findByText("Missing keywords")).toBeTruthy();
    expect(getListingGaps).toHaveBeenCalledWith("t", "p1");
    expect(screen.getByText(/your live Amazon title/)).toBeTruthy();
    expect(screen.getByText(/No Amazon read for this phrase yet/)).toBeTruthy();
    const draft = screen.getByText(/Draft title with selected/).closest("button") as HTMLButtonElement;
    expect(draft.disabled).toBe(true); // nothing picked yet
    fireEvent.click(screen.getByLabelText(/memory foam/));
    fireEvent.click(draft);
    expect(await screen.findByText("Orthopedic Dog Bed with Washable Cover")).toBeTruthy();
    expect(writeListingCopy).toHaveBeenCalledWith("t", "p1", ["memory foam"]);
  });

  it("says why the check could not run", async () => {
    vi.mocked(getKeywords).mockResolvedValue(keywords());
    vi.mocked(getListingGaps).mockRejectedValue(new ApiError(409, "This product has no search phrase yet."));
    render(<KeywordsReport token="t" />);
    fireEvent.click(await screen.findByText("Find missing keywords"));
    expect(await screen.findByText("This product has no search phrase yet.")).toBeTruthy();
  });
});
