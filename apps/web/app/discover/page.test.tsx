import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/discover" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session: { accessToken: "tok", organizationId: "o", role: "client_admin" }, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getDiscovery: vi.fn(), getCreatorDiscovery: vi.fn(), followCreator: vi.fn(), unfollowCreator: vi.fn() };
});

import { ApiError, followCreator, getCreatorDiscovery, getDiscovery, unfollowCreator, type CreatorPost, type Discovery } from "@/lib/api";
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

afterEach(() => vi.clearAllMocks());

describe("the Discover page", () => {
  it("shows the Amazon listings and rising-search ideas for the client's phrases", async () => {
    vi.mocked(getDiscovery).mockResolvedValue(discovery);
    vi.mocked(getCreatorDiscovery).mockResolvedValue({ tracked_phrases: 1, creators: [], product_leads: [] });
    render(<DiscoverPage />);
    expect(await screen.findByText("Cork Yoga Mat 6mm")).toBeTruthy();
    expect(screen.getByText("BEST SELLER")).toBeTruthy();
    expect(screen.getByText("3,000 bought last month")).toBeTruthy();
    expect(screen.getByText("yoga mat for kids")).toBeTruthy();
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
