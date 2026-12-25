import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api")>()), getSupplierOffers: vi.fn(), getBrandAccounts: vi.fn() }));

import { BrandAccounts, offerFacts, SupplierOffers } from "@/components/MarketSources";
import { ApiError, getBrandAccounts, getSupplierOffers, type SupplierOffer } from "@/lib/api";

const offer = (over: Partial<SupplierOffer>): SupplierOffer => ({
  site: "alibaba", title: "Yoga mat TPE", url: "https://www.alibaba.com/product-detail/1.html", image_url: null, supplier: "Mat Co", price: 2.5, price_max: 3.1,
  currency: "USD", rating: 4.8, min_order: 100, order_unit: "pieces", sold_count: 1200, supplier_years: 6, supplier_country: "CN", reorder_rate_pct: 24,
  verified_supplier: true, read_on: "2026-12-20", ...over,
});
const bare = offer({ title: "Plain mat", url: "https://www.aliexpress.us/item/2.html", site: "aliexpress", supplier: null, supplier_country: null, price_max: null, rating: null,
  min_order: null, order_unit: null, sold_count: null, supplier_years: null, reorder_rate_pct: null, verified_supplier: null });

afterEach(() => vi.clearAllMocks());

describe("SupplierOffers", () => {
  it("shows the price range and supplier facts, and switches phrase", async () => {
    vi.mocked(getSupplierOffers).mockResolvedValue({ tracked: 3, phrases: [{ phrase: "yoga mat", offers: [offer({})] }, { phrase: "dog bed", offers: [offer({ title: "Dog bed", url: "https://x.example/3" })] }] });
    render(<SupplierOffers token="t" />);
    expect(await screen.findByText(/Yoga mat TPE/)).toBeTruthy();
    expect(screen.getByText("$2.50 to $3.10")).toBeTruthy();
    expect(screen.getByText("Minimum order 100 pieces · 1,200 sold · 24% of buyers reorder · 6 years on the site · Verified supplier · Rated 4.8 of 5")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "dog bed" }));
    expect(screen.getByText(/^Dog bed/)).toBeTruthy();
    expect(screen.queryByText(/Yoga mat TPE/)).toBeNull();
  });

  it("invents nothing for an offer without facts", () => { expect(offerFacts(bare)).toEqual([]); });

  it("says when nothing was read yet, and why a load failed", async () => {
    vi.mocked(getSupplierOffers).mockResolvedValueOnce({ tracked: 1, phrases: [] });
    const { unmount } = render(<SupplierOffers token="t" />);
    expect(await screen.findByText(/No supplier offers yet for your 1 phrase\./)).toBeTruthy();
    unmount();
    vi.mocked(getSupplierOffers).mockRejectedValueOnce(new ApiError(500, "Server said no"));
    render(<SupplierOffers token="t" />);
    expect(await screen.findByText("Server said no")).toBeTruthy();
    expect(screen.queryByText(/Loading/)).toBeNull();
  });
});

describe("BrandAccounts", () => {
  it("shows followers, their change and the newest posts; a hidden count is not shown as zero", async () => {
    const account = { account: "youtube:@mats", platform: "youtube", handle: "@mats", title: "Mats", url: "https://www.youtube.com/@mats", image_url: null, verified: true,
      followers: 12500, followers_gained: 500, gained_since: "2026-12-17", read_on: "2026-12-24", posts: [{ title: "New mat", url: "https://y.example/1", views: 900, posted_on: "2026-12-23" }] };
    vi.mocked(getBrandAccounts).mockResolvedValue([account, { ...account, account: "tiktok:@hid", platform: "tiktok", handle: "@hid", title: "Hidden", followers: null, followers_gained: null, gained_since: null, posts: [] }]);
    render(<BrandAccounts token="t" />);
    expect(await screen.findByText("12,500")).toBeTruthy();
    expect(screen.getByText("+500 since 2026-12-17")).toBeTruthy();
    expect(screen.getByText("900 views · 2026-12-23")).toBeTruthy();
    expect(screen.getByText("Not shown")).toBeTruthy();
  });

  it("says when no account is followed", async () => {
    vi.mocked(getBrandAccounts).mockResolvedValue([]);
    render(<BrandAccounts token="t" />);
    expect(await screen.findByText(/No brand accounts are followed yet/)).toBeTruthy();
  });
});
