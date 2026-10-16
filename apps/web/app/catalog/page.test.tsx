import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const session = { accessToken: "tok", organizationId: "o", role: "client_admin" }; // one object, as the real hook keeps it
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/catalog" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock("@/components/AnalysisPanel", () => ({ AnalysisPanel: () => null }));
vi.mock("@/components/ProductImport", () => ({ ProductImport: () => null }));
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listProducts: vi.fn(), deleteProduct: vi.fn(), deleteCatalog: vi.fn(), startEnrichmentBatch: vi.fn() };
});

import { ApiError, deleteCatalog, deleteProduct, listProducts, type Product } from "@/lib/api";
import CatalogPage from "@/app/catalog/page";

const product = (id: string, name: string): Product => ({ id, name, status: "active", image_url: "https://img/x.jpg", sku: null, price: 20, category: "pet_supplies", description: null, tags: null, attributes: null } as unknown as Product);

afterEach(() => { vi.resetAllMocks(); session.role = "client_admin"; }); // reset: a test's unused queued answers must not leak into the next

describe("deleting from the catalog", () => {
  it("warns before deleting one product, deletes it on confirm and reloads the list", async () => {
    vi.mocked(listProducts).mockResolvedValueOnce([product("p1", "Dog Bed"), product("p2", "Cat Tree")]).mockResolvedValueOnce([product("p2", "Cat Tree")]);
    vi.mocked(deleteProduct).mockResolvedValue(undefined);
    render(<CatalogPage />);
    fireEvent.click(await screen.findByLabelText("Delete Dog Bed"));
    expect(screen.getByText("Delete “Dog Bed”?")).toBeTruthy();
    expect(screen.getByText(/no longer tracked/)).toBeTruthy();
    expect(deleteProduct).not.toHaveBeenCalled(); // nothing happens before the client confirms
    fireEvent.click(screen.getByText("Delete product"));
    await waitFor(() => expect(deleteProduct).toHaveBeenCalledWith("tok", "p1"));
    await waitFor(() => expect(screen.queryByText("Dog Bed")).toBeNull());
    expect(screen.queryByText("Delete “Dog Bed”?")).toBeNull();
  });

  it("cancelling changes nothing", async () => {
    vi.mocked(listProducts).mockResolvedValue([product("p1", "Dog Bed")]);
    render(<CatalogPage />);
    fireEvent.click(await screen.findByLabelText("Delete Dog Bed"));
    fireEvent.click(screen.getByText("Cancel"));
    expect(deleteProduct).not.toHaveBeenCalled();
    expect(screen.queryByText("Delete “Dog Bed”?")).toBeNull();
  });

  it("deleting the whole catalog needs the word typed, then deletes everything", async () => {
    vi.mocked(listProducts).mockResolvedValueOnce([product("p1", "Dog Bed"), product("p2", "Cat Tree")]).mockResolvedValueOnce([]);
    vi.mocked(deleteCatalog).mockResolvedValue({ deleted: 2 });
    render(<CatalogPage />);
    fireEvent.click(await screen.findByText("Delete catalog"));
    expect(screen.getByText("Delete all 2 products?")).toBeTruthy();
    expect(screen.getByText(/market ideas and uploaded sales rows are kept/)).toBeTruthy();
    const confirm = screen.getAllByText("Delete catalog").at(-1)!.closest("button")!;
    expect(confirm.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: "DELETE" } });
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    await waitFor(() => expect(deleteCatalog).toHaveBeenCalledWith("tok"));
  });

  it("says when a delete fails and keeps the product", async () => {
    vi.mocked(listProducts).mockResolvedValue([product("p1", "Dog Bed")]);
    vi.mocked(deleteProduct).mockRejectedValue(new ApiError(500, "boom"));
    render(<CatalogPage />);
    fireEvent.click(await screen.findByLabelText("Delete Dog Bed"));
    fireEvent.click(screen.getByText("Delete product"));
    expect(await screen.findByText("boom")).toBeTruthy();
    expect(screen.getAllByText("Dog Bed").length).toBeGreaterThan(0);
  });

  it("words the warning for a one-product catalog", async () => {
    vi.mocked(listProducts).mockResolvedValue([product("p1", "Dog Bed")]);
    render(<CatalogPage />);
    fireEvent.click(await screen.findByText("Delete catalog"));
    expect(screen.getByText("Delete the 1 product in your catalog?")).toBeTruthy();
  });

  it("a viewer sees no delete buttons", async () => {
    session.role = "client_viewer";
    vi.mocked(listProducts).mockResolvedValue([product("p1", "Dog Bed")]);
    render(<CatalogPage />);
    expect(await screen.findByText("Dog Bed")).toBeTruthy();
    expect(screen.queryByLabelText("Delete Dog Bed")).toBeNull();
    expect(screen.queryByText("Delete catalog")).toBeNull();
  });
});
