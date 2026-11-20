import type React from "react";
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/admin/market-data" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const sessionMock = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "platform_admin" }, ready: true })); // one object, as the real hook keeps it
vi.mock("@/lib/session", () => ({ useRequireSession: () => sessionMock }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listMarketCaptures: vi.fn() };
});

import { listMarketCaptures } from "@/lib/api";
import AdminMarketDataPage from "@/app/admin/market-data/page";

beforeEach(() => vi.mocked(listMarketCaptures).mockResolvedValue([
  { marketplace: "ajio", country: "IN", source: "scraper", captured_on: "2026-11-08", queries: 12, rows: 480 },
  { marketplace: "flipkart", country: "IN", source: "collector", captured_on: "2026-11-06", queries: 6, rows: 237 },
]));
afterEach(() => vi.clearAllMocks());

describe("Admin -> Market data", () => {
  it("lists what is stored per capture and where it came from, with no upload", async () => {
    render(<AdminMarketDataPage />);
    expect(await screen.findByText("ajio")).toBeTruthy();
    expect(screen.getByText("product scraper")).toBeTruthy();
    expect(screen.getByText("our collector")).toBeTruthy();
    expect(screen.getByText("480")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Upload/ })).toBeNull();
    expect(screen.queryByLabelText("Market data file")).toBeNull();
  });
});
