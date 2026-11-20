import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/admin/stores" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const sessionMock = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "platform_admin" }, ready: true })); // one object, as the real hook keeps it
vi.mock("@/lib/session", () => ({ useRequireSession: () => sessionMock }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listCompetitorStores: vi.fn(), addCompetitorStore: vi.fn(), updateCompetitorStore: vi.fn() };
});

import { addCompetitorStore, listCompetitorStores, updateCompetitorStore, type CompetitorStore } from "@/lib/api";
import AdminStoresPage from "@/app/admin/stores/page";

const store = (over: Partial<CompetitorStore> = {}): CompetitorStore => ({
  id: "s1", domain: "allbirds.com", kind: "unknown", status: "pending", source: "client", allow_stealth: false, product_url_pattern: null,
  locale_path: null, suggested_name: null, notes: null, robots_allows: null, robots_checked_at: null, last_crawled_at: null, product_count: null,
  consecutive_failures: 0, last_error: null, blocked_at: null, unfinished: false, credits_30d: 0, use_llm: false, ...over,
});

beforeEach(() => vi.mocked(listCompetitorStores).mockResolvedValue({
  counts: { pending: 1, approved: 3, rejected: 0, blocked: 1 }, credits_30d: 412, credits_this_month: 300, budget_stops: { this_month: 2, last_month: 1 },
  stores: [store()], competitor_names: ["Hoka", "On Running"],
}));
afterEach(() => vi.clearAllMocks());

describe("Admin -> Stores", () => {
  it("lists the stores waiting for review, the credits used, the dropped count and the competitor names without a domain", async () => {
    render(<AdminStoresPage />);
    expect(await screen.findByText("allbirds.com")).toBeTruthy();
    expect(screen.getByText("412")).toBeTruthy();
    expect(screen.getByText(/1 approved store\(s\) dropped/)).toBeTruthy();
    expect(screen.getByText(/Hoka, On Running/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Read weekly (3)" })).toBeTruthy();
    expect(screen.getByText(/Two months in a row/)).toBeTruthy();  // the month budget stopped runs this month and last
    expect(listCompetitorStores).toHaveBeenCalledWith("tok", { status: "pending" });
  });

  it("approves a store, and unblocks a dropped one", async () => {
    vi.mocked(updateCompetitorStore).mockResolvedValue(store({ status: "approved" }));
    render(<AdminStoresPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve allbirds.com" }));
    await waitFor(() => expect(updateCompetitorStore).toHaveBeenCalledWith("tok", "s1", { status: "approved" }));

    vi.mocked(listCompetitorStores).mockResolvedValue({
      counts: { pending: 0, approved: 1, rejected: 0, blocked: 1 }, credits_30d: 3, credits_this_month: 3, budget_stops: { this_month: 0, last_month: 0 }, competitor_names: [],
      stores: [store({ id: "s2", domain: "hoka.com", status: "approved", blocked_at: "2026-10-25T03:00:00Z", last_error: "blocked (403/429/503 or a bot page)", consecutive_failures: 3 })],
    });
    fireEvent.click(screen.getByRole("button", { name: /Read weekly/ }));
    expect(await screen.findByText(/dropped 2026-10-25: blocked/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Unblock hoka.com" }));
    await waitFor(() => expect(updateCompetitorStore).toHaveBeenCalledWith("tok", "s2", { unblock: true }));
    const ai = screen.getByRole("button", { name: "Use AI extraction for hoka.com" }) as HTMLButtonElement;
    await waitFor(() => expect(ai.disabled).toBe(false));
    fireEvent.click(ai);
    await waitFor(() => expect(updateCompetitorStore).toHaveBeenCalledWith("tok", "s2", { use_llm: true }));
  });

  it("adds a store by address and says when it is read", async () => {
    vi.mocked(addCompetitorStore).mockResolvedValue(store({ domain: "gymshark.com", status: "approved", source: "admin" }));
    render(<AdminStoresPage />);
    fireEvent.change(await screen.findByLabelText("New store domain"), { target: { value: " https://www.gymshark.com/ " } });
    fireEvent.click(screen.getByRole("button", { name: /Add store/ }));
    await waitFor(() => expect(addCompetitorStore).toHaveBeenCalledWith("tok", { domain: "https://www.gymshark.com/" }));
    expect(await screen.findByText(/gymshark.com is read from the next daily run/)).toBeTruthy();
  });
});
