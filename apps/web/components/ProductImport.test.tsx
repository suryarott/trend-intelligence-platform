import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, createProduct: vi.fn() };
});

import * as api from "@/lib/api";
import { ProductImport } from "./ProductImport";

describe("adding a product by hand", () => {
  it("sends the launch date when one is picked and leaves it out when not", async () => {
    vi.mocked(api.createProduct).mockImplementation(async (_t, body) => ({
      id: "p1", name: body.name, description: null, category: null, tags: null, attributes: null, source: "manual",
      status: "active", sku: null, image_url: null, price: null, launch_date: body.launch_date ?? null, search_phrase: null,
    }));
    await act(async () => render(<ProductImport token="tok" />));
    await userEvent.type(screen.getByPlaceholderText("Product name *"), "Kurta");
    await userEvent.type(screen.getByLabelText("Launch date"), "2026-10-05");
    await userEvent.click(screen.getByRole("button", { name: /Add product/ }));
    await waitFor(() => expect(api.createProduct).toHaveBeenCalledWith("tok", expect.objectContaining({ name: "Kurta", launch_date: "2026-10-05" })));

    await userEvent.type(screen.getByPlaceholderText("Product name *"), "Saree");
    await userEvent.click(screen.getByRole("button", { name: /Add product/ }));
    await waitFor(() => expect(api.createProduct).toHaveBeenLastCalledWith("tok", expect.objectContaining({ name: "Saree", launch_date: undefined })));
  });
});
