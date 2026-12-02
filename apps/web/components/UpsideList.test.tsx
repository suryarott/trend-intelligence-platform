import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getUpside: vi.fn(), downloadUpsideCsv: vi.fn() };
});

import { downloadUpsideCsv, getUpside, type UpsideChecks, type UpsideItem } from "@/lib/api";
import { MARKET } from "@/lib/market";
import { adLine, marketplaceName, Breakdown, checksLine, metaAdsLine, MetaAdsNote, returnsLine, returnsValue, salesLine, UpsideList, viralityLine } from "@/components/UpsideList";

const item = (over: Partial<UpsideItem> = {}): UpsideItem => ({
  asin: "B000000001", title: "Slow Feeder Dog Bowl", url: "https://www.amazon.com/dp/B000000001", price: 20, chart: "Dog supplies", chart_rank: 5,
  chart_change: 3, new_on_chart: false, phrase: "slow feeder bowl", social_phrase: "slow feeder bowl", bought_past_month: 4000, bought_before: 1000, reviews: 170, reviews_per_day: 10,
  social_growth_pct: { tiktok: 12.5 }, views_per_day: 806293, creator_mentions: null, mentioned_by: [], supplier_cost: 6, referral_fee: 3, fulfilment_fee: 5.5,
  unit_margin: 5.5, monthly_upside: 22000, sales_speed: 92, virality: 80, returns: 96, score: 89, parts_used: 3,
  breakdown: [
    { part: "sales_speed", name: "bought", value: 4000, percentile: 95 }, { part: "sales_speed", name: "sales_growth", value: 3, percentile: 99 },
    { part: "virality", name: "velocity", value: 0.4, percentile: null, weight: 0.3, basis: "TikTok hashtag posts +4.0% a week" }, { part: "virality", name: "volatility_penalty", value: 0.2, percentile: null, weight: -0.15 },
    { part: "returns", name: "upside", value: 22000, percentile: 96 },
  ], stage: "Rising", stage_reason: "monthly sales +300%", ...over,
});

const NONE: UpsideChecks = { checked: 0, rose: 0, held: 0, fell: 0, gone: 0, top_rose_pct: null, bottom_rose_pct: null, enough: false };

afterEach(() => vi.clearAllMocks());

describe("the evidence lines", () => {
  it("say what each part rests on", () => {
    expect(salesLine(item())).toBe("4,000 bought last month, up from 1,000 · +10 reviews a day · #5 in Dog supplies, up 3 places");
    expect(salesLine(item({ bought_before: 4000, chart_change: null, new_on_chart: true, reviews_per_day: 0 }))).toBe("4,000 bought last month, same as 4,000 · #5 in Dog supplies, new on the chart");
    expect(salesLine(item({ bought_past_month: null, chart_rank: null, reviews_per_day: null }))).toBe("No sales figures yet");
    expect(viralityLine(item())).toBe("TikTok posts +12.5% a week · 806,293 video views a day");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null }))).toBe("Virality is the trend-strength formula for “slow feeder bowl”: see how the score is worked out.");
    expect(viralityLine(item({ virality: null, social_phrase: null, social_growth_pct: {}, views_per_day: null }))).toBe(
      "No virality score: its title names none of your search phrases, so there is nothing to measure yet (counted as 50).");
    expect(viralityLine(item({ virality: null, social_growth_pct: {}, views_per_day: 900 }))).toBe(
      "No virality score: no signals yet for “slow feeder bowl” (counted as 50). Seen: 900 video views a day");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null, creator_mentions: 2, mentioned_by: ["ana", "ben"] }))).toBe("posted by 2 tracked creators (@ana, @ben)");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null, creator_mentions: 1, mentioned_by: ["ana"] }))).toBe("posted by 1 tracked creator (@ana)");
    expect(viralityLine(item({ social_growth_pct: {}, views_per_day: null, creator_mentions: 0 }))).toMatch(/^Virality is the trend-strength formula/);
    expect(viralityLine(item({ phrase: null, social_phrase: "cat litter", views_per_day: null }))).toBe("TikTok posts +12.5% a week · for “cat litter”, named in its title");
    expect(returnsLine(item())).toBe("$20.00 − $3.00 referral − $5.50 fulfilment − $6.00 supplier = $5.50 a unit × 4,000 = about $22,000.00 a month");
    expect(returnsLine(item({ monthly_upside: null }))).toBe("$20.00 − $3.00 referral − $5.50 fulfilment − $6.00 supplier = $5.50 a unit. Amazon shows no monthly sales for this listing, so there is no monthly figure.");
    expect(returnsValue(item())).toBe("about $22,000.00 a month");
    expect(returnsValue(item({ monthly_upside: null }))).toBe("$5.50 a unit");
    expect(returnsValue(item({ monthly_upside: null, unit_margin: null }))).toBe("no price yet");
    expect(returnsLine(item({ price: null, unit_margin: null }))).toBe("No price yet");
  });
});

describe("ad pressure", () => {
  it("says how much of the phrase's newest search was sponsored, and nothing when there is no reading", () => {
    const ads = { phrase: "slow feeder bowl", captured_on: "2026-11-22", sponsored: 3, results: 12, share: 0.25 };
    expect(adLine(item({ ad_pressure: ads }))).toBe(`Ads: 25% of 12 results sponsored in the ${MARKET.amazon} search for “slow feeder bowl” (not in the score)`);
    expect(adLine(item({ marketplace: "flipkart", ad_pressure: { ...ads, phrase: "Women's sarees", marketplace: "flipkart", share: 0.3, results: 10 } }))).toBe(
      "Ads: 30% of 10 results sponsored in the Flipkart page “Women's sarees” (not in the score)");
    expect(adLine(item())).toBeNull();
    expect(adLine(item({ ad_pressure: null }))).toBeNull();
  });
});

describe("meta ads", () => {
  const meta = { phrase: "slow feeder bowl", country: "US", captured_on: "2026-11-24", ads: 30, reported_total: 4100, advertisers: 12, new_advertisers: 3,
    top: [{ name: "Brand A", ads: 6, url: "https://www.facebook.com/ads/library/?view_all_page_id=1" }, { name: "Brand B", ads: 2, url: null }] };

  it("says how many brands advertise the phrase on Meta and how many are new, and nothing when it was never searched", () => {
    expect(metaAdsLine(meta)).toBe("Meta ads: 12 brands advertising “slow feeder bowl” on Facebook and Instagram, 3 new this week (searched 2026-11-24, not in the score)");
    expect(metaAdsLine({ ...meta, advertisers: 1, new_advertisers: 0 })).toBe("Meta ads: 1 brand advertising “slow feeder bowl” on Facebook and Instagram (searched 2026-11-24, not in the score)");
    expect(metaAdsLine({ ...meta, advertisers: 0, new_advertisers: 0, top: [] })).toBe("Meta ads: no brands advertising “slow feeder bowl” on Facebook or Instagram (searched 2026-11-24)");
    expect(metaAdsLine(null)).toBeNull();
    expect(metaAdsLine(undefined)).toBeNull();
  });

  it("adds our scraper's free count of active ads, and shows the count alone before the brand search has run", () => {
    expect(metaAdsLine({ ...meta, active_ads: 1240, active_ads_on: "2026-11-25" })).toBe("Meta ads: 12 brands advertising “slow feeder bowl” on Facebook and Instagram, 3 new this week, 1,240 active ads in all (searched 2026-11-24, not in the score)");
    const countOnly = { ...meta, ads: 0, reported_total: null, advertisers: 0, new_advertisers: 0, top: [], brands_searched: false, active_ads: 1, active_ads_on: "2026-11-25" };
    expect(metaAdsLine(countOnly)).toBe("Meta ads: 1 active ad for “slow feeder bowl” on Facebook and Instagram (counted 2026-11-25, not in the score)");
    expect(metaAdsLine({ ...countOnly, active_ads: null })).toBeNull();
  });

  it("links the top brands to Meta's Ad Library", () => {
    const { container } = render(<MetaAdsNote ads={meta} />);
    const link = container.querySelector("a");
    expect(link?.textContent).toBe("Brand A");
    expect(link?.getAttribute("href")).toBe(meta.top[0].url);
    expect(link?.getAttribute("rel")).toBe("noopener noreferrer");
    expect(container.textContent).toMatch(/Top: Brand A \(6\), Brand B \(2\)$/);
    expect(render(<MetaAdsNote ads={null} />).container.textContent).toBe("");
  });
});

describe("other marketplaces", () => {
  it("name the marketplace and say it is that marketplace that shows no monthly sales", () => {
    expect(marketplaceName("walmart")).toBe("Walmart");
    expect(marketplaceName("amazon")).toBe(MARKET.amazon);
    expect(marketplaceName(undefined)).toBe(MARKET.amazon);
    expect(returnsLine(item({ marketplace: "walmart", monthly_upside: null, bought_past_month: null }))).toMatch(/Walmart shows no monthly sales for this listing/);
  });

  it("show a marketplace chip on a card that is not from Amazon", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 1, checks: NONE,
      items: [item({ asin: "walmart:123", marketplace: "walmart", url: "https://www.walmart.com/ip/123" })] });
    render(<UpsideList token="t" />);
    expect(await screen.findByText("Walmart")).toBeTruthy();
  });
});

describe("UpsideList", () => {
  it("shows each product with its score, three parts and the 'not yet checked' label, and offers the spreadsheet", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 1, items: [item({ virality: null })], checks: NONE });
    vi.mocked(downloadUpsideCsv).mockResolvedValue(undefined);
    render(<UpsideList token="t" />);
    expect(await screen.findByText("Slow Feeder Dog Bowl")).toBeTruthy();
    expect(screen.getByText("89")).toBeTruthy();
    expect(screen.getByText("not yet checked")).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Virality part" }).getAttribute("aria-valuenow")).toBe("50"); // no data: drawn as average
    expect(screen.getByText("How the score is worked out")).toBeTruthy();
    expect(screen.queryByText(/Products selling in Pet Supplies/)).toBeNull(); // the long explanation was removed (owner, 2026-10-16)
    fireEvent.click(screen.getByRole("button", { name: /Download spreadsheet/ }));
    await waitFor(() => expect(downloadUpsideCsv).toHaveBeenCalledWith("t"));
  });

  it("explains an empty list: no industries chosen, or nothing collected yet", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: [], candidates: 0, items: [], checks: NONE });
    const { unmount } = render(<UpsideList token="t" />);
    expect(await screen.findByText(/Choose your industries/)).toBeTruthy();
    unmount();
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 0, items: [], checks: NONE });
    render(<UpsideList token="t" />);
    expect(await screen.findByText(/No market products collected for your industries yet/)).toBeTruthy();
  });
});


describe("Breakdown", () => {
  it("shows each measurement's value and rank, the part as their average, and the score sum", () => {
    render(<Breakdown item={item({ virality: 39, score: 66 })} />);
    expect(screen.getByText("4,000 · rank 95/100")).toBeTruthy();
    expect(screen.getByText("+300% · rank 99/100")).toBeTruthy();
    expect(screen.getByText("0.40 × 30%")).toBeTruthy();
    expect(screen.getByText("TikTok hashtag posts +4.0% a week")).toBeTruthy();
    expect(screen.getByText("0.20 × −15%")).toBeTruthy();
    expect(screen.getByText("39/100 = 100 × the sum below")).toBeTruthy();
    expect(screen.getByText(/\(92 \+ 39\) ÷ 2 = 66\. Est\. returns is shown for reference and is not part of the score/)).toBeTruthy();
    expect(screen.getByText(/Virality is the trend-strength formula for “slow feeder bowl”/)).toBeTruthy();
  });
});


describe("lifecycle and the 28-day check", () => {
  it("shows the stage and why on each card, and the check results in the header", async () => {
    vi.mocked(getUpside).mockResolvedValue({ industries: ["Pet Supplies"], candidates: 1, items: [item({ stage: "Peaking", stage_reason: "rising last week, flat now" })],
      checks: { checked: 34, rose: 14, held: 12, fell: 6, gone: 2, top_rose_pct: 63.6, bottom_rose_pct: 18.2, enough: true } });
    render(<UpsideList token="t" />);
    expect(await screen.findByText("Peaking")).toBeTruthy();
    expect(screen.getByText("rising last week, flat now")).toBeTruthy();
    expect(screen.getByText("checked on 34 picks")).toBeTruthy();
    expect(screen.getByText(/Checked 34 past picks 28 days later: 14 rose, 12 held, 6 fell, 2 left the chart\. Of the top third by score 63\.6% rose/)).toBeTruthy();
  });

  it("says plainly when nothing is checked yet, and when too few are", () => {
    expect(checksLine(NONE)).toMatch(/No pick has been checked yet/);
    expect(checksLine({ ...NONE, checked: 1, held: 1 })).toBe("Checked 1 past pick 28 days later: 0 rose, 1 held, 0 fell. The score counts as checked from 30 picks.");
  });
});
