import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/billing" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const session = { accessToken: "t", organizationId: "o", role: "client_admin", userEmail: "me@example.com" };
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getBilling: vi.fn(), startCheckout: vi.fn(), openBillingPortal: vi.fn() };
});

import { ApiError, getBilling, startCheckout, type Billing } from "@/lib/api";
import BillingPage from "@/app/billing/page";

afterEach(() => {
  vi.clearAllMocks();
  session.role = "client_admin";
});

const plans = [
  { key: "starter", name: "Starter", products: 10, price_tracked: 10, users: 1, purchasable: true },
  { key: "growth", name: "Growth", products: 15, price_tracked: 15, users: 5, purchasable: true },
  { key: "scale", name: "Scale", products: 20, price_tracked: 20, users: 15, purchasable: false },
];
const billing = (over: Partial<Billing> = {}): Billing => ({
  plan: "pilot", plan_name: "Pilot", billing_status: "none", access: "active", provider: "stripe",
  trial_ends_at: "2999-12-22T00:00:00Z", current_period_end: null, can_manage: false,
  products: { used: 14, limit: 15 }, price_tracked: { used: 3, limit: 15 }, users: { used: 2, limit: 5 }, plans, ...over,
});

describe("the billing page", () => {
  it("shows the plan, what is used of each limit, and the pilot's end", async () => {
    vi.mocked(getBilling).mockResolvedValue(billing());
    render(<BillingPage />);
    expect(await screen.findByText("Pilot")).toBeTruthy();
    expect(screen.getByText("14 of 15")).toBeTruthy();
    expect(screen.getByRole("meter", { name: "Products tracked" }).getAttribute("aria-valuenow")).toBe("14");
    expect(screen.getByText(/Your pilot runs until/)).toBeTruthy();
    expect(screen.getByText("Contact us to subscribe")).toBeTruthy(); // Scale has no price on this server
  });

  it("does not tell a pilot past its end to choose a plan by a date gone by", async () => {
    vi.mocked(getBilling).mockResolvedValue(billing({ trial_ends_at: "2020-01-01T00:00:00Z" }));
    render(<BillingPage />);
    expect(await screen.findByText(/Your pilot is still running/)).toBeTruthy();
    expect(screen.queryByText(/before then/)).toBeNull();
  });

  it("starts a checkout for the chosen plan and shows the API's refusal", async () => {
    vi.mocked(getBilling).mockResolvedValue(billing());
    vi.mocked(startCheckout).mockRejectedValue(new ApiError(503, "Online payment isn't set up yet. Please contact us to subscribe."));
    render(<BillingPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Choose Growth/ }));
    await waitFor(() => expect(vi.mocked(startCheckout)).toHaveBeenCalledWith("t", "growth"));
    expect(await screen.findByText(/isn't set up yet/)).toBeTruthy();
  });

  it("says a lapsed subscription paused the work, and offers Manage to a paying admin only", async () => {
    vi.mocked(getBilling).mockResolvedValue(billing({ plan: "growth", plan_name: "Growth", billing_status: "canceled", access: "lapsed" }));
    const { unmount } = render(<BillingPage />);
    expect(await screen.findByText(/Your subscription has ended/)).toBeTruthy();
    expect(screen.queryByText("Current plan")).toBeNull(); // a lapsed plan is not current: it can be bought again
    unmount();

    vi.mocked(getBilling).mockResolvedValue(billing({ plan: "growth", billing_status: "past_due", access: "grace", can_manage: true }));
    session.role = "viewer";
    render(<BillingPage />);
    expect(await screen.findByText(/didn't go through/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Manage subscription/ })).toBeNull();
  });
});
