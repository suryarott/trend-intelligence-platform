import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BudgetPlan, BuyListItem } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getBudgetPlan: vi.fn() };
});

import { ApiError, getBudgetPlan } from "@/lib/api";
import { BudgetPlanner, budgetSummary } from "@/components/BudgetPlanner";

const line = (product_name: string, over: Partial<BuyListItem> = {}) => ({ product_id: product_name, product_name, supplier: null, order_qty: 400, ...over }) as BuyListItem;

const plan = (over: Partial<BudgetPlan> = {}): BudgetPlan => ({
  generated_on: "2026-11-22", currency: "INR",
  bought: [{ ...line("Kolhapuri chappal", { supplier: "Bata" }), budget_qty: 300, budget_value: 300000, cut: true }],
  deferred: [line("Slide sandal")], unpriced: [line("Mojari")],
  totals: { budget: 300000, spent: 300000, left: 0, deferred_value: 150200 }, ...over,
});

describe("budgetSummary", () => {
  it("says what is spent, what is left and what waits", () => {
    expect(budgetSummary(plan())).toBe("Spend ₹300,000.00 of ₹300,000.00. ₹0.00 left. ₹150,200.00 of orders wait.");
    expect(budgetSummary(plan({ totals: { budget: 1000, spent: 800, left: 200, deferred_value: 0 } }))).toBe("Spend ₹800.00 of ₹1,000.00. ₹200.00 left.");
  });
});

describe("BudgetPlanner", () => {
  it("plans the amount entered and shows cut, waiting and unpriced orders", async () => {
    vi.mocked(getBudgetPlan).mockResolvedValue(plan());
    render(<BudgetPlanner token="t" />);
    fireEvent.change(screen.getByLabelText("Budget"), { target: { value: "300000" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(getBudgetPlan).toHaveBeenCalledWith("t", 300000));
    expect(await screen.findByText("(of 400)")).toBeTruthy();
    expect(screen.getByText("Waits for the next budget: Slide sandal.")).toBeTruthy();
    expect(screen.getByText(/1 order with no unit cost could not be planned: Mojari/)).toBeTruthy();
  });

  it("refuses a zero amount without calling the server, and shows a server error", async () => {
    vi.mocked(getBudgetPlan).mockReset().mockRejectedValue(new ApiError(422, "Input should be greater than 0"));
    render(<BudgetPlanner token="t" />);
    fireEvent.change(screen.getByLabelText("Budget"), { target: { value: "0" } });
    fireEvent.submit(screen.getByLabelText("Budget").closest("form")!);  // past the browser's own min check
    expect(await screen.findByText("Enter an amount above zero.")).toBeTruthy();
    expect(getBudgetPlan).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Budget"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText("Input should be greater than 0")).toBeTruthy();
  });
});
