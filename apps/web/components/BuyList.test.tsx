import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BuyList, BuyListItem, ForecastAccuracyReport, OverrideEntry, PurchaseOrder } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual, getBuyList: vi.fn(), getForecastAccuracy: vi.fn(), getOverrides: vi.fn(), setOverride: vi.fn(), downloadBuyListCsv: vi.fn(),
    getPurchaseOrders: vi.fn(), createPurchaseOrder: vi.fn(), receivePurchaseOrder: vi.fn(), cancelPurchaseOrder: vi.fn(), downloadPurchaseOrders: vi.fn(),
  };
});

import {
  ApiError, cancelPurchaseOrder, createPurchaseOrder, downloadBuyListCsv, downloadPurchaseOrders, getBuyList, getForecastAccuracy, getOverrides, getPurchaseOrders,
  receivePurchaseOrder, setOverride,
} from "@/lib/api";
import { AccuracyPanel, BuyListPanel, ChangesPanel, OverrideDialog, orderByText, orderStateText, stockAgeText, supplierGroups } from "@/components/BuyList";

const buy = vi.mocked(getBuyList);
const accuracy = vi.mocked(getForecastAccuracy);
const overrides = vi.mocked(getOverrides);
const save = vi.mocked(setOverride);

const item = (over: Partial<BuyListItem> = {}): BuyListItem => ({
  product_id: "p1", product_name: "Kashmir Willow Cricket Bat", sku: "KW-1", on_hand: 40,
  stock_as_of: "2026-10-05T00:15:00+00:00", stock_source: "shopify", stock_age_days: 0, stock_stale: false, on_order: 0,
  unit_cost: null, order_value: null, stock_value: null, on_order_value: null, weekly_rate: 80, rate_source: "sales", trend_multiplier: 1.2,
  adjusted_weekly: 96, weeks_of_cover: 0.4, risk_level: "CRITICAL", lead_time_days: 28, recommended_qty: 500, order_qty: 500, order_by: "2026-10-05",
  days_until_order: 0, urgency: "now", why: "Stock covers 0.4 weeks; supplier lead time is 4 weeks.", trend_name: "Cricket bats", trend_driven: true, override: null, supplier: null, moq: 1, ...over,
});

const NO_VALUES = { orders: 0, order_value: 0, orders_without_cost: 0, stock_value: 0, on_order_value: 0, stock_without_cost: 0 };

const list = (items: BuyListItem[], values: Partial<BuyList["values"]> = {}): BuyList => ({
  generated_on: "2026-10-05", items,
  counts: { now: items.filter((i) => i.urgency === "now").length, this_week: items.filter((i) => i.urgency === "this_week").length, this_month: 0, later: 0, total: items.length },
  currency: "USD", values: { ...NO_VALUES, ...values },
});

const order = (over: Partial<PurchaseOrder> = {}): PurchaseOrder => ({
  id: "o1", product_id: "p1", product_name: "Kashmir Willow Cricket Bat", sku: "KW-1", qty: 300, supplier: "Acme", placed_on: "2026-10-05",
  expected_on: "2026-11-02", status: "open", received_on: null, recommended_qty: 500, state: "on_the_way", counted: true, ...over,
});

beforeEach(() => vi.mocked(getPurchaseOrders).mockResolvedValue([]));
afterEach(() => vi.clearAllMocks());

describe("values at cost", () => {
  it("shows what each order costs, what the list costs and what the stock is worth", async () => {
    buy.mockResolvedValue(list(
      [item({ product_id: "a", product_name: "Bat", order_qty: 500, unit_cost: 31.5, order_value: 15750 }), item({ product_id: "b", product_name: "Ball", order_qty: 100 })],
      { orders: 2, order_value: 15750, orders_without_cost: 1, stock_value: 12400, on_order_value: 3100, stock_without_cost: 2 },
    ));
    render(<BuyListPanel token="t" role="client_admin" />);
    const row = (await screen.findByRole("link", { name: "Bat" })).closest("tr")!;
    expect(within(row).getByText("$15,750.00")).toBeTruthy();
    const other = screen.getByRole("link", { name: "Ball" }).closest("tr")!;
    expect(within(other).queryByText(/\$/)).toBeNull();  // no cost: no value, never $0
    expect(screen.getByText(/Orders on this list:/).textContent).toContain("$15,750.00 at cost (1 has no unit cost)");
    expect(screen.getByText(/Stock on hand:/).textContent).toContain("$12,400.00 at cost, plus $3,100.00 on order");
    expect(screen.getByText(/2 products with stock have no unit cost yet/)).toBeTruthy();
  });

  it("says nothing about values when no product has a cost or stock", async () => {
    buy.mockResolvedValue(list([item()], { orders: 1, orders_without_cost: 1 }));
    render(<BuyListPanel token="t" role="client_admin" />);
    await screen.findByRole("link", { name: "Kashmir Willow Cricket Bat" });
    expect(screen.queryByText(/at cost/)).toBeNull();
  });

  it("uses the organization's currency", async () => {
    buy.mockResolvedValue({ ...list([item({ order_value: 4200, unit_cost: 42 })], { orders: 1, order_value: 4200 }), currency: "INR" });
    render(<BuyListPanel token="t" role="client_admin" />);
    expect(await screen.findByText(/Orders on this list:/)).toBeTruthy();
    expect(screen.getByText(/Orders on this list:/).textContent).toContain("₹4,200.00");
  });
});

describe("orders on the way", () => {
  it("says when an order is due, late, or should already be in the stock count", () => {
    expect(orderStateText(order())).toBe("Due Nov 2");
    expect(orderStateText(order({ state: "late", expected_on: "2026-10-20" }))).toBe("Late: was due Oct 20");
    expect(orderStateText(order({ state: "in_stock_count", expected_on: "2026-10-20" }))).toBe("Due Oct 20: your latest stock count should include it. Mark it received");
  });

  it("shows what is on order beside the stock on hand", async () => {
    buy.mockResolvedValue(list([item({ on_order: 300 })]));
    render(<BuyListPanel token="t" role="client_admin" />);
    const row = (await screen.findByRole("link", { name: "Kashmir Willow Cricket Bat" })).closest("tr")!;
    expect(within(row).getByText("+300 on order")).toBeTruthy();
  });

  it("marks an order as placed with the suggested quantity and the lead time as the default arrival", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-05T12:00:00Z"));
    try {
      buy.mockResolvedValue(list([item({ order_qty: 500, lead_time_days: 28, supplier: "Acme" })]));
      vi.mocked(createPurchaseOrder).mockResolvedValue(order({ qty: 450 }));
      render(<BuyListPanel token="t" role="client_admin" />);
      fireEvent.click(await screen.findByRole("button", { name: "Mark Kashmir Willow Cricket Bat as ordered" }));
      const dialog = screen.getByRole("dialog");
      expect(within(dialog).getByText(/with Acme/)).toBeTruthy();
      expect((within(dialog).getByLabelText("Expected to arrive") as HTMLInputElement).value).toBe("2026-11-02");
      fireEvent.change(within(dialog).getByLabelText("Units ordered"), { target: { value: "450" } });
      fireEvent.click(within(dialog).getByRole("button", { name: "Save order" }));
      await waitFor(() => expect(createPurchaseOrder).toHaveBeenCalledWith("t", { product_id: "p1", qty: 450, expected_on: "2026-11-02" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(buy).toHaveBeenCalledTimes(2);  // reloaded: the list now works from stock plus this order
    } finally {
      vi.useRealTimers();
    }
  });

  it("offers no order button when nothing needs ordering, and none to a viewer", async () => {
    buy.mockResolvedValue(list([item({ product_id: "a", product_name: "Bat", order_qty: 0 })]));
    const { unmount } = render(<BuyListPanel token="t" role="client_admin" />);
    await screen.findByRole("link", { name: "Bat" });
    expect(screen.queryByRole("button", { name: /as ordered/ })).toBeNull();
    unmount();
    buy.mockResolvedValue(list([item()]));
    render(<BuyListPanel token="t" role="viewer" />);
    await screen.findByRole("link", { name: "Kashmir Willow Cricket Bat" });
    expect(screen.queryByRole("button", { name: /as ordered/ })).toBeNull();
  });

  it("lists open orders and marks one received or cancelled", async () => {
    buy.mockResolvedValue(list([]));
    vi.mocked(getPurchaseOrders).mockResolvedValue([order(), order({ id: "o2", product_name: "Ball", state: "late", expected_on: "2026-10-01" })]);
    vi.mocked(receivePurchaseOrder).mockResolvedValue(order({ status: "received" }));
    vi.mocked(cancelPurchaseOrder).mockResolvedValue(order({ id: "o2", status: "cancelled" }));
    render(<BuyListPanel token="t" role="client_manager" />);
    expect(await screen.findByText("On order (2)")).toBeTruthy();
    expect(screen.getByText("Late: was due Oct 1").className).toContain("text-amber-300");
    fireEvent.click(screen.getByRole("button", { name: "Received Kashmir Willow Cricket Bat" }));
    await waitFor(() => expect(receivePurchaseOrder).toHaveBeenCalledWith("t", "o1"));
    fireEvent.click(screen.getByRole("button", { name: "Cancel order for Ball" }));
    await waitFor(() => expect(cancelPurchaseOrder).toHaveBeenCalledWith("t", "o2"));
  });

  it("downloads the open orders for suppliers as a spreadsheet or a PDF, a viewer too", async () => {
    buy.mockResolvedValue(list([]));
    vi.mocked(getPurchaseOrders).mockResolvedValue([order()]);
    vi.mocked(downloadPurchaseOrders).mockResolvedValueOnce().mockRejectedValueOnce(new ApiError(404, "There are no open orders to export."));
    render(<BuyListPanel token="t" role="viewer" />);
    fireEvent.click(await screen.findByRole("button", { name: "Download purchase orders as CSV" }));
    await waitFor(() => expect(downloadPurchaseOrders).toHaveBeenCalledWith("t", "csv"));
    fireEvent.click(screen.getByRole("button", { name: "Download purchase orders as PDF" }));
    await waitFor(() => expect(downloadPurchaseOrders).toHaveBeenCalledWith("t", "pdf"));
    expect(await screen.findByText("There are no open orders to export.")).toBeTruthy();
  });

  it("shows a viewer the open orders without the buttons, and nothing when none are open", async () => {
    buy.mockResolvedValue(list([]));
    vi.mocked(getPurchaseOrders).mockResolvedValue([order()]);
    const { unmount } = render(<BuyListPanel token="t" role="viewer" />);
    expect(await screen.findByText("On order (1)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Received/ })).toBeNull();
    unmount();
    vi.mocked(getPurchaseOrders).mockResolvedValue([]);
    render(<BuyListPanel token="t" role="client_admin" />);
    await screen.findByText("Nothing to order right now.");
    expect(screen.queryByText(/On order \(/)).toBeNull();
  });
});

describe("orderByText", () => {
  it("reads naturally whether the date is ahead, today or already past", () => {
    expect(orderByText({ order_by: "2026-10-12", days_until_order: 7 })).toBe("Oct 12");
    expect(orderByText({ order_by: "2026-10-05", days_until_order: 0 })).toBe("Today");
    expect(orderByText({ order_by: "2026-10-02", days_until_order: -3 })).toBe("Oct 2 (3 days ago)");
    expect(orderByText({ order_by: null, days_until_order: null })).toBe("n/a");
  });
});

describe("how old the stock count is", () => {
  it("says when the count was taken and where it came from", () => {
    expect(stockAgeText({ on_hand: 40, stock_age_days: 0, stock_source: "shopify" })).toBe("Stock updated today, from Shopify");
    expect(stockAgeText({ on_hand: 40, stock_age_days: 1, stock_source: "manual" })).toBe("Stock updated yesterday, typed in");
    expect(stockAgeText({ on_hand: 40, stock_age_days: 9, stock_source: "csv" })).toBe("Stock updated 9 days ago, from your file");
    expect(stockAgeText({ on_hand: 40, stock_age_days: 30, stock_source: null })).toBe("Stock updated 30 days ago");  // dated before sources were kept
    expect(stockAgeText({ on_hand: 40, stock_age_days: null, stock_source: null })).toBe("Stock date unknown");
    expect(stockAgeText({ on_hand: null, stock_age_days: null, stock_source: null })).toBeNull();
  });

  it("flags old counts on their row and says how to keep stock current", async () => {
    buy.mockResolvedValue(list([
      item({ product_id: "a", product_name: "Bat" }),
      item({ product_id: "b", product_name: "Ball", stock_age_days: 9, stock_source: "csv", stock_stale: true }),
    ]));
    render(<BuyListPanel token="t" role="client_admin" />);
    const old = await screen.findByText("Stock updated 9 days ago, from your file");
    expect(old.className).toContain("text-amber-300");
    expect(screen.getByText("Stock updated today, from Shopify").className).not.toContain("text-amber-300");
    expect(screen.getByText(/1 product's stock was last updated over a week ago/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Sales Data" }).getAttribute("href")).toBe("/sales");
  });

  it("shows no warning when every count is recent", async () => {
    buy.mockResolvedValue(list([item()]));
    render(<BuyListPanel token="t" role="client_admin" />);
    await screen.findByText("Stock updated today, from Shopify");
    expect(screen.queryByText(/stock was last updated over a week ago/)).toBeNull();
  });
});

describe("suppliers", () => {
  it("groups orders by supplier, case ignored, named ones A-Z and the unset group last", () => {
    const groups = supplierGroups([
      item({ product_id: "a", supplier: "Zeta", order_qty: 10 }), item({ product_id: "b", supplier: "acme", order_qty: 5 }),
      item({ product_id: "c", supplier: "Acme", order_qty: 7 }), item({ product_id: "d", supplier: null, order_qty: 3 }),
      item({ product_id: "e", supplier: "Zeta", order_qty: 0 }),
    ]);
    expect(groups).toEqual([
      { name: "acme", orders: 2, units: 12, value: null }, { name: "Zeta", orders: 1, units: 10, value: null }, { name: "", orders: 1, units: 3, value: null },
    ]);
  });

  it("adds up each supplier's orders at cost, leaving out those with no cost", () => {
    const groups = supplierGroups([
      item({ product_id: "a", supplier: "Acme", order_qty: 10, order_value: 120.5 }), item({ product_id: "b", supplier: "Acme", order_qty: 5, order_value: 0.25 }),
      item({ product_id: "c", supplier: "Acme", order_qty: 7, order_value: null }), item({ product_id: "d", supplier: "Acme", order_qty: 0, order_value: 0 }),
    ]);
    expect(groups).toEqual([{ name: "Acme", orders: 3, units: 22, value: 120.75 }]);
  });

  it("filters to one supplier and downloads only that supplier's order", async () => {
    buy.mockResolvedValue(list([item({ product_id: "a", product_name: "Bat", supplier: "Acme" }), item({ product_id: "b", product_name: "Ball", supplier: "Zeta" })]));
    render(<BuyListPanel token="t" role="client_admin" />);
    fireEvent.click(await screen.findByRole("button", { name: "Acme (1)" }));
    expect(screen.queryByText("Ball")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Download Acme order/ }));
    await waitFor(() => expect(vi.mocked(downloadBuyListCsv)).toHaveBeenCalledWith("t", "Acme"));
  });

  it("shows no supplier filter when no product has a supplier", async () => {
    buy.mockResolvedValue(list([item()]));
    render(<BuyListPanel token="t" role="client_admin" />);
    await screen.findByText("Kashmir Willow Cricket Bat");
    expect(screen.queryByText("Supplier")).toBeNull();
  });
});

describe("BuyListPanel", () => {
  it("shows the order, how it was worked out, and the urgency", async () => {
    buy.mockResolvedValue(list([item()]));
    render(<BuyListPanel token="t" role="client_admin" />);
    const row = (await screen.findByRole("link", { name: "Kashmir Willow Cricket Bat" })).closest("tr")!;
    expect(within(row).getByText("Order now")).toBeTruthy();
    expect(within(row).getByText("500")).toBeTruthy();
    expect(within(row).getByText("96/wk")).toBeTruthy();
    expect(within(row).getByText("from your sales")).toBeTruthy();
    expect(within(row).getByText(/supplier lead time is 4 weeks/)).toBeTruthy();
    expect(screen.getByText("1 to order now")).toBeTruthy();
  });

  it("marks a changed quantity with what we suggested and the client's reason", async () => {
    buy.mockResolvedValue(list([item({ order_qty: 600, override: { qty: 600, was: 500, reason: "supplier discount at 600", at: null } })]));
    render(<BuyListPanel token="t" role="client_admin" />);
    expect(await screen.findByText("changed from 500")).toBeTruthy();
    expect(screen.getByText(/Your reason: supplier discount at 600/)).toBeTruthy();
  });

  it("lets an editor change a quantity but not a viewer", async () => {
    buy.mockResolvedValue(list([item()]));
    const { unmount } = render(<BuyListPanel token="t" role="viewer" />);
    await screen.findByRole("link", { name: "Kashmir Willow Cricket Bat" });
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    unmount();
    render(<BuyListPanel token="t" role="client_manager" />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("asks for products that need no order only when told to", async () => {
    buy.mockResolvedValue(list([]));
    render(<BuyListPanel token="t" role="client_admin" />);
    expect(await screen.findByText("Nothing to order right now.")).toBeTruthy();
    expect(buy).toHaveBeenLastCalledWith("t", false);
    fireEvent.click(screen.getByLabelText(/Show products that need no order/));
    await waitFor(() => expect(buy).toHaveBeenLastCalledWith("t", true));
  });

  it("shows the reason when the list cannot be loaded", async () => {
    buy.mockRejectedValue(new ApiError(500, "Internal error"));
    render(<BuyListPanel token="t" role="client_admin" />);
    expect(await screen.findByText("Internal error")).toBeTruthy();
  });
});

describe("OverrideDialog", () => {
  const open = () => {
    const onSaved = vi.fn();
    render(<OverrideDialog token="t" item={item()} onClose={vi.fn()} onSaved={onSaved} />);
    return onSaved;
  };

  it("will not save until there is a reason", () => {
    open();
    const button = screen.getByRole("button", { name: "Save change" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Why/), { target: { value: "  " } });
    expect(button.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Why/), { target: { value: "bulk discount" } });
    expect(button.disabled).toBe(false);
  });

  it("will not save a fractional or negative quantity", () => {
    open();
    fireEvent.change(screen.getByLabelText(/Why/), { target: { value: "bulk discount" } });
    const button = screen.getByRole("button", { name: "Save change" }) as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText(/Units you will order/), { target: { value: "12.5" } });
    expect(button.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Units you will order/), { target: { value: "-3" } });
    expect(button.disabled).toBe(true);
  });

  it("saves the quantity and trimmed reason, then tells the page", async () => {
    const onSaved = open();
    save.mockResolvedValue({ id: "o1" });
    fireEvent.change(screen.getByLabelText(/Units you will order/), { target: { value: "650" } });
    fireEvent.change(screen.getByLabelText(/Why/), { target: { value: "  bulk discount  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save change" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("t", "p1", { qty: 650, reason: "bulk discount" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("keeps the dialog open and shows why when the save is refused", async () => {
    const onSaved = open();
    save.mockRejectedValue(new ApiError(409, "There is no recommendation for this product yet, so there is nothing to change."));
    fireEvent.change(screen.getByLabelText(/Why/), { target: { value: "bulk discount" } });
    fireEvent.click(screen.getByRole("button", { name: "Save change" }));
    expect(await screen.findByText(/nothing to change/)).toBeTruthy();
    expect(onSaved).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "Save change" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("AccuracyPanel", () => {
  const report = (over: Partial<ForecastAccuracyReport> = {}): ForecastAccuracyReport => ({
    portfolio: { products_with_sales: 3, ready: 2, insufficient: 1, stale: 0, wmape: 0.14, naive_wmape: 0.22, bias_pct: -6, improvement_pct: 36 },
    products: [
      { product_id: "p1", product_name: "Bat", sku: "B", state: "ready", weeks_of_history: 30, method: "holt", wmape: 0.1, naive_wmape: 0.2, bias_pct: -6, improvement_pct: 50 },
      { product_id: "p2", product_name: "New Glove", sku: "G", state: "insufficient", weeks_of_history: 4, weeks_needed: 8 },
    ],
    reconciliation: { weeks: [{ week_start: "2026-09-21", forecast: 410, actual: 395, products: 2 }], wmape: 0.04, note: null, products: 2 }, ...over,
  });

  it("states the typical miss against the plain average, and the lean", async () => {
    accuracy.mockResolvedValue(report());
    render(<AccuracyPanel token="t" />);
    expect((await screen.findByText(/typically off by/)).textContent).toContain("14%");
    expect(screen.getByText(/off by 22%\. That is 36% better/)).toBeTruthy();
    expect(screen.getByText(/forecasts too low by about 6%/)).toBeTruthy();
    expect(screen.getByText("395")).toBeTruthy(); // what really sold, next to the forecast of 410
    expect(screen.getByText(/Not forecast yet: 1 with too few weeks of sales, 0 with sales that stopped/)).toBeTruthy();
    expect(screen.getByText(/Across 2 products/)).toBeTruthy();
  });

  it("is honest that there is nothing to measure yet", async () => {
    accuracy.mockResolvedValue(report({
      portfolio: { products_with_sales: 1, ready: 0, insufficient: 1, stale: 0, wmape: null, naive_wmape: null, bias_pct: null, improvement_pct: 0 },
      products: [], reconciliation: { weeks: [], wmape: null, note: "Forecasts are saved every Monday.", products: 0 },
    }));
    render(<AccuracyPanel token="t" />);
    expect(await screen.findByText(/No product has enough sales to check yet/)).toBeTruthy();
    expect(screen.getByText("Forecasts are saved every Monday.")).toBeTruthy();
  });
});

describe("ChangesPanel", () => {
  const entry = (over: Partial<OverrideEntry>): OverrideEntry => ({
    id: "o1", product_id: "p1", product_name: "Bat", recommended_qty: 500, override_qty: 650, reason: "bulk discount", decided_on: "2026-08-03",
    evaluated_on: "2026-09-28", status: "evaluated", needed: 620, winner: "override", ...over,
  });

  it("scores each change once its days have passed and leaves the rest pending", async () => {
    overrides.mockResolvedValue({
      summary: { total: 2, evaluated: 1, override_closer: 1, recommendation_closer: 0, same: 0, pending: 1 },
      items: [entry({}), entry({ id: "o2", status: "pending", needed: null, winner: null, evaluated_on: "2026-11-30" })],
    });
    render(<ChangesPanel token="t" />);
    expect(await screen.findByText("Your number was closer")).toBeTruthy();
    expect(screen.getByText("620 were needed")).toBeTruthy();
    expect(screen.getByText("Checked after Nov 30")).toBeTruthy();
    expect(screen.getByText(/Of 1 change that has run its course, your number was closer 1 time, ours 0 times\./)).toBeTruthy();
  });

  it("does not declare a winner before any change has run its course", async () => {
    overrides.mockResolvedValue({
      summary: { total: 1, evaluated: 0, override_closer: 0, recommendation_closer: 0, same: 0, pending: 1 },
      items: [entry({ status: "pending", needed: null, winner: null })],
    });
    render(<ChangesPanel token="t" />);
    expect(await screen.findByText(/too early to say whose number was closer/)).toBeTruthy();
  });

  it("explains the feature when nothing has been changed yet", async () => {
    overrides.mockResolvedValue({ summary: { total: 0, evaluated: 0, override_closer: 0, recommendation_closer: 0, same: 0, pending: 0 }, items: [] });
    render(<ChangesPanel token="t" />);
    expect(await screen.findByText(/You have not changed any quantities/)).toBeTruthy();
  });
});
