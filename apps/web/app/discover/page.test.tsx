import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/discover" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const sessionMock = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "client_admin" }, ready: true })); // one object, as the real hook keeps it
vi.mock("@/lib/session", () => ({ useRequireSession: () => sessionMock }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getDiscovery: vi.fn(), getCreatorDiscovery: vi.fn(), getViralProducts: vi.fn(), followCreator: vi.fn(), unfollowCreator: vi.fn(),
    getDiscoveryCategories: vi.fn().mockResolvedValue({ limit: 10, categories: [] }) };
});

import { ApiError, followCreator, getCreatorDiscovery, getDiscovery, getViralProducts, unfollowCreator, type CreatorPost, type Discovery, type ViralProduct } from "@/lib/api";
import DiscoverPage from "@/app/discover/page";

const listing = { asin: "B1", title: "Cork Yoga Mat 6mm", rank: 2, price: 39.5, reviews: 1200, bought_past_month: 3000, best_seller: true, amazon_choice: false, fast_seller: false, url: "https://www.amazon.com/dp/B1" };
const discovery: Discovery = {
  tracked: 1,
  phrases: [{
    phrase: "yoga mat", kind: "product", products: ["Cork Yoga Mat"], marketplace_products: [listing], fast_sellers: [], amazon_checked: null, amazon_rating: null, buyers: null,
    searches: [{ query: "yoga mat for kids", growth_pct: 250, days_seen: 2, new_words: ["kids"], in_catalogue: false, shares_words: true }],
  }],
} as Discovery;
const creator = (over: Partial<CreatorPost> = {}): CreatorPost => ({
  platform: "TikTok", creator: "@yogi", creator_key: "yogi", followed: false, handle: "yogi", profile_url: "https://www.tiktok.com/@yogi",
  post_url: "https://www.tiktok.com/@yogi/video/1", post_text: "my new mat", niche: null, products: ["Cork Yoga Mat"], followers: 5000, views: 100,
  engagement: 50, posts_seen: 1, published_at: null, seen_at: null, ...over,
});

const viral = (over: Partial<ViralProduct> = {}): ViralProduct => ({
  phrase: "dog bed", kind: "idea", products: ["Orthopedic dog bed"], views_per_day: 806293, videos: 12, reach_rank: 1, reach_of: 8, vs_size: null,
  social_growth_pct: {}, next_count_on: null, amazon: null, ...over,
});

beforeEach(() => vi.mocked(getViralProducts).mockResolvedValue({ tracked: 3, products: [] }));
afterEach(() => vi.clearAllMocks());

describe("the Discover page", () => {
  it("leads with the products taking off: hashtag growth, views a day and the Amazon listing selling more, as measured", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockResolvedValue({ tracked_phrases: 1, creators: [], product_leads: [] });
    vi.mocked(getViralProducts).mockResolvedValue({ tracked: 3, products: [
      viral({ phrase: "slow feeder bowl", kind: "product", social_growth_pct: { tiktok: 12.5, instagram: -1 }, views_per_day: null,
        amazon: { asin: "B2", title: "Bowl", price: 12, reviews: 40, bought_past_month: 3000, bought_before: 2000, url: "https://www.amazon.com/dp/B2" } }),
      viral({ next_count_on: "2026-10-20" }),
    ] });
    render(<DiscoverPage />);
    expect(await screen.findByText("slow feeder bowl")).toBeTruthy();
    expect(screen.getByText("TikTok +12.5% / week · Instagram -1.0% / week")).toBeTruthy();
    expect(screen.getByText(/3,000 bought last month, up from 2,000/)).toBeTruthy();
    expect(screen.getByText("YOU SELL IT")).toBeTruthy();
    expect(screen.getByText(/second count due/)).toBeTruthy();
    expect(screen.getByText("806,293 · 1 of 8")).toBeTruthy();
  });

  it("shows the creators' product mentions on the Creators tab, not with the product leads", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockResolvedValue({ tracked_phrases: 1, creators: [], product_leads: [{ product_phrase: "Ring Light", mentions: 2, evidence: [] }] });
    render(<DiscoverPage />);
    await screen.findByText("Cork Yoga Mat 6mm");
    expect(screen.queryByText("Ring Light")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Creators/ }));
    expect(screen.getByText("Ring Light")).toBeTruthy();
  });

  it("shows the Amazon listings for the client's phrases; rising searches are on Trends Explorer, not repeated here", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockResolvedValue({ tracked_phrases: 1, creators: [], product_leads: [] });
    render(<DiscoverPage />);
    expect(await screen.findByText("Cork Yoga Mat 6mm")).toBeTruthy();
    expect(screen.getByText("BEST SELLER")).toBeTruthy();
    expect(screen.getByText("3,000 bought last month")).toBeTruthy();
    expect(screen.queryByText("yoga mat for kids")).toBeNull();
  });

  it("still shows the products when the creator feed fails, and says so", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockRejectedValue(new ApiError(500, "boom"));
    render(<DiscoverPage />);
    expect(await screen.findByText("Cork Yoga Mat 6mm")).toBeTruthy();
    expect(screen.getByText("Creator feed: boom")).toBeTruthy();
  });

  it("follows and unfollows a creator, and lists followed creators in the watch list", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockResolvedValue({ tracked_phrases: 1, creators: [creator(), creator({ creator: "@other", creator_key: "other", followers: 10 })], product_leads: [] });
    vi.mocked(followCreator).mockResolvedValue({ platform: "TikTok", creator_key: "yogi", creator_name: "@yogi", profile_url: null });
    vi.mocked(unfollowCreator).mockResolvedValue(undefined);
    render(<DiscoverPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Creators/ }));
    fireEvent.click(screen.getAllByRole("button", { name: "Follow" })[0]);
    await waitFor(() => expect(followCreator).toHaveBeenCalledWith("tok", expect.objectContaining({ creator_key: "yogi" })));
    expect(await screen.findByRole("button", { name: "Following" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Your watch list/ }));
    expect(screen.getByText("@yogi")).toBeTruthy();
    expect(screen.queryByText("@other")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Following" }));
    await waitFor(() => expect(unfollowCreator).toHaveBeenCalledWith("tok", expect.objectContaining({ creator_key: "yogi" })));
  });
});

describe("Market discovery tab", () => {
  it("opens the category explorer", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockResolvedValue({ creators: [], product_leads: [] } as never);
    vi.mocked(getViralProducts).mockResolvedValue({ products: [], tracked: 0 } as never);
    render(<DiscoverPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Market discovery/ }));
    expect(await screen.findByText("Explore a category you don’t sell yet")).toBeTruthy();
  });
});
