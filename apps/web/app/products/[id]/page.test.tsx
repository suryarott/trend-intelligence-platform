import type React from "react";
import { Suspense } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "client_admin" }, ready: true }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), back: vi.fn() }), usePathname: () => "/products/p1" }));
vi.mock("next/link", () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
// One stable session object: the page reloads whenever the session changes identity.
vi.mock("@/lib/session", () => ({ useRequireSession: () => auth }));
const market = vi.hoisted(() => ({ MARKET: { code: "US" as "US" | "IN", country: "United States", amazon: "Amazon US", currency: "USD" } }));
vi.mock("@/lib/market", () => market);
// The cards below the header load their own data; not what these tests are about.
vi.mock("@/components/MarketTrendCard", () => ({ MarketTrendCard: () => null }));
vi.mock("@/components/MarketplaceMomentumCard", () => ({ MarketplaceMomentumCard: () => null }));
vi.mock("@/components/PricePositionCard", () => ({ PricePositionCard: () => null }));
vi.mock("@/components/CompetitorStores", () => ({ StoreMatchesCard: () => null }));
vi.mock("@/components/ForecastCard", () => ({ ForecastCard: () => null }));
vi.mock("@/components/DemandEvents", () => ({ DemandEvents: () => null }));
vi.mock("@/components/ProductEnrichmentCard", () => ({ ProductEnrichmentCard: () => null }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    getProduct: vi.fn(),
    getProductTrends: vi.fn(),
    getProductInventory: vi.fn(),
    getProductPurchaseRecommendations: vi.fn(),
    getProductDemandSignal: vi.fn(),
    updateProduct: vi.fn(),
  };
});

import * as api from "@/lib/api";
import ProductDetailPage from "@/app/products/[id]/page";

const product: api.Product = {
  id: "p1", name: "Trail Vest", description: null, category: "outdoor", tags: null,
  attributes: { client_category: "Running Gear" }, source: "csv", status: "active", sku: null, image_url: null, price: null,
  launch_date: null, search_phrase: "trail vest",
};

beforeEach(() => {
  vi.mocked(api.getProduct).mockResolvedValue(product);
  vi.mocked(api.getProductTrends).mockResolvedValue([]);
  vi.mocked(api.getProductInventory).mockRejectedValue(new Error("none"));
  vi.mocked(api.getProductPurchaseRecommendations).mockResolvedValue([]);
  vi.mocked(api.getProductDemandSignal).mockResolvedValue([]);
  vi.mocked(api.updateProduct).mockImplementation(async (_t, _id, body) => ({ ...product, ...body }));
});
afterEach(() => {
  vi.clearAllMocks();
  auth.session.role = "client_admin";
  market.MARKET.code = "US";
});

async function renderPage() {
  await act(async () => {
    render(
      <Suspense fallback={null}>
        <ProductDetailPage params={Promise.resolve({ id: "p1" })} />
      </Suspense>,
    );
  });
}

describe("the product's category", () => {
  it("offers the 11 categories by name, saves the one picked, and keeps the seller's own label shown", async () => {
    await renderPage();
    const select = (await screen.findByRole("combobox", { name: "Category" })) as HTMLSelectElement;
    const options = Array.from(select.options).map((o) => o.textContent);
    expect(options).toHaveLength(11);
    expect(options).toContain("Fitness & Wellness");
    expect(options).toContain("Other");
    expect(select.value).toBe("outdoor");
    expect(screen.getByText("Your category")).toBeTruthy();
    expect(screen.getByText("Running Gear")).toBeTruthy();

    await userEvent.selectOptions(select, "Apparel");
    await waitFor(() => expect(api.updateProduct).toHaveBeenCalledWith("tok", "p1", { category: "apparel" }));
    await waitFor(() => expect(select.value).toBe("apparel"));
    expect(screen.getByText("Running Gear")).toBeTruthy();
  });

  it("says so when the save is refused and leaves the category as it was", async () => {
    vi.mocked(api.updateProduct).mockRejectedValue(new api.ApiError(422, "category must be one of: apparel, ..."));
    await renderPage();
    const select = (await screen.findByRole("combobox", { name: "Category" })) as HTMLSelectElement;
    await userEvent.selectOptions(select, "Home");
    expect((await screen.findByRole("alert")).textContent).toMatch(/category must be one of/);
    expect(select.value).toBe("outdoor");
  });

  it("is read-only for a viewer", async () => {
    auth.session.role = "client_viewer";
    await renderPage();
    expect(await screen.findByText("Outdoor")).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Category" })).toBeNull();
  });
});

describe("the product's launch date", () => {
  it("saves a date an editor picks and clears it when emptied", async () => {
    await renderPage();
    const field = (await screen.findByLabelText("Launch date")) as HTMLInputElement;
    await userEvent.type(field, "2026-03-02");
    await act(async () => field.blur());
    await waitFor(() => expect(api.updateProduct).toHaveBeenCalledWith("tok", "p1", { launch_date: "2026-03-02" }));
    await userEvent.clear(field);
    await act(async () => field.blur());
    await waitFor(() => expect(api.updateProduct).toHaveBeenLastCalledWith("tok", "p1", { launch_date: null }));
  });

  it("shows a refused save", async () => {
    vi.mocked(api.updateProduct).mockRejectedValue(new api.ApiError(422, "launch date 1980-01-01 must be between 2000 and two years from today"));
    await renderPage();
    const field = (await screen.findByLabelText("Launch date")) as HTMLInputElement;
    await userEvent.type(field, "1980-01-01");
    await act(async () => field.blur());
    expect((await screen.findByRole("alert")).textContent).toMatch(/must be between 2000/);
  });

  it("is read-only for a viewer", async () => {
    auth.session.role = "client_viewer";
    vi.mocked(api.getProduct).mockResolvedValue({ ...product, launch_date: "2026-03-02" });
    await renderPage();
    expect(await screen.findByText("Launch 2026-03-02")).toBeTruthy();
    expect(screen.queryByLabelText("Launch date")).toBeNull();
  });
});

describe("the product's search phrase", () => {
  it("saves a phrase an editor corrects and ignores an empty one", async () => {
    await renderPage();
    const field = (await screen.findByLabelText("Searched as")) as HTMLInputElement;
    expect(field.value).toBe("trail vest");
    await userEvent.clear(field);
    await act(async () => field.blur());
    expect(api.updateProduct).not.toHaveBeenCalled();
    await userEvent.type(field, "running vest");
    await act(async () => field.blur());
    await waitFor(() => expect(api.updateProduct).toHaveBeenCalledWith("tok", "p1", { search_phrase: "running vest" }));
  });

  it("is read-only for a viewer", async () => {
    auth.session.role = "client_viewer";
    await renderPage();
    expect(await screen.findByText(/Searched as .trail vest./)).toBeTruthy();
    expect(screen.queryByLabelText("Searched as")).toBeNull();
  });
});

describe("the product's Flipkart FSN", () => {
  it("is not asked for on the US server", async () => {
    await renderPage();
    await screen.findByLabelText("Launch date");
    expect(screen.queryByLabelText("Flipkart FSN")).toBeNull();
  });

  it("saves what an editor types on the India server and clears it when emptied", async () => {
    market.MARKET.code = "IN";
    await renderPage();
    const field = (await screen.findByLabelText("Flipkart FSN")) as HTMLInputElement;
    await userEvent.type(field, "ktagz7yqh8xj2mpa");
    await act(async () => field.blur());
    await waitFor(() => expect(api.updateProduct).toHaveBeenCalledWith("tok", "p1", { flipkart_fsn: "ktagz7yqh8xj2mpa" }));
    await userEvent.clear(field);
    await act(async () => field.blur());
    await waitFor(() => expect(api.updateProduct).toHaveBeenLastCalledWith("tok", "p1", { flipkart_fsn: null }));
  });

  it("is read-only for a viewer", async () => {
    market.MARKET.code = "IN";
    auth.session.role = "client_viewer";
    vi.mocked(api.getProduct).mockResolvedValue({ ...product, flipkart_fsn: "KTAGZ7YQH8XJ2MPA" });
    await renderPage();
    expect(await screen.findByText("FSN KTAGZ7YQH8XJ2MPA")).toBeTruthy();
    expect(screen.queryByLabelText("Flipkart FSN")).toBeNull();
  });
});
