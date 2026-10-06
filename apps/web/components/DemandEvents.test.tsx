import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DemandEvent } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getDemandEvents: vi.fn(), acknowledgeDemandEvent: vi.fn() };
});

import { ApiError, acknowledgeDemandEvent, getDemandEvents } from "@/lib/api";
import { DemandEvents, KIND_LABEL } from "@/components/DemandEvents";

const get = vi.mocked(getDemandEvents);
const ack = vi.mocked(acknowledgeDemandEvent);

const event = (over: Partial<DemandEvent> = {}): DemandEvent => ({
  id: "e1", product_id: "p1", product_name: "Cricket bat", kind: "sales_surge", headline: "Selling 60% faster than usual: 128 last week against about 80.",
  details: {}, created_at: new Date().toISOString(), acknowledged: false, ...over,
});

afterEach(() => vi.clearAllMocks());

describe("DemandEvents", () => {
  it("shows nothing at all when there are no events, so a quiet week is a quiet page", async () => {
    get.mockResolvedValue([]);
    const { container } = render(<DemandEvents token="t" role="client_admin" />);
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("lists each event with its product, the headline and what kind it is", async () => {
    get.mockResolvedValue([event(), event({ id: "e2", product_id: "p2", product_name: "Yoga mat", kind: "search_surge", headline: "Google searches for this product are up 42% over the last 4 weeks." })]);
    render(<DemandEvents token="t" role="client_admin" />);
    expect(await screen.findByText("Demand signals")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Cricket bat" }).getAttribute("href")).toBe("/products/p1");
    expect(screen.getByText(/Selling 60% faster than usual/)).toBeTruthy();
    expect(screen.getByText(/Google searches for this product are up 42%/)).toBeTruthy();
    expect(screen.getByText(new RegExp(KIND_LABEL.search_surge))).toBeTruthy();
    expect(get).toHaveBeenCalledWith("t", undefined);
  });

  it("on a product's own page asks for just that product and does not repeat its name", async () => {
    get.mockResolvedValue([event()]);
    render(<DemandEvents token="t" role="client_admin" productId="p1" />);
    expect(await screen.findByText(/Selling 60% faster/)).toBeTruthy();
    expect(get).toHaveBeenCalledWith("t", "p1");
    expect(screen.queryByRole("link", { name: "Cricket bat" })).toBeNull();
  });

  it("'Got it' acknowledges the event and takes it off the list", async () => {
    get.mockResolvedValue([event(), event({ id: "e2", headline: "A second one" })]);
    ack.mockResolvedValue(undefined);
    render(<DemandEvents token="t" role="client_manager" />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Got it" }))[0]);
    await waitFor(() => expect(ack).toHaveBeenCalledWith("t", "e1"));
    await waitFor(() => expect(screen.queryByText(/Selling 60% faster/)).toBeNull());
    expect(screen.getByText(/A second one/)).toBeTruthy();
  });

  it("keeps the event on the list if acknowledging fails", async () => {
    get.mockResolvedValue([event()]);
    ack.mockRejectedValue(new ApiError(500, "boom"));
    render(<DemandEvents token="t" role="client_admin" />);
    fireEvent.click(await screen.findByRole("button", { name: "Got it" }));
    await waitFor(() => expect(ack).toHaveBeenCalled());
    expect(screen.getByText(/Selling 60% faster/)).toBeTruthy();
  });

  it("lets a viewer read the events but not acknowledge them", async () => {
    get.mockResolvedValue([event()]);
    render(<DemandEvents token="t" role="viewer" />);
    expect(await screen.findByText(/Selling 60% faster/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Got it" })).toBeNull();
  });

  it("shows nothing rather than an error if the events cannot be loaded", async () => {
    get.mockRejectedValue(new ApiError(500, "down"));
    const { container } = render(<DemandEvents token="t" role="client_admin" />);
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});
