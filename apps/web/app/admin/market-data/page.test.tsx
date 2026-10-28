import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/admin/market-data" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session: { accessToken: "tok", organizationId: "o", role: "platform_admin" }, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listMarketCaptures: vi.fn(), uploadMarketListings: vi.fn(), downloadMarketTemplate: vi.fn() };
});

import { listMarketCaptures, uploadMarketListings } from "@/lib/api";
import AdminMarketDataPage from "@/app/admin/market-data/page";

beforeEach(() => vi.mocked(listMarketCaptures).mockResolvedValue([
  { marketplace: "meesho", country: "IN", source: "upload", captured_on: "2026-10-27", queries: 12, rows: 480 },
]));
afterEach(() => vi.clearAllMocks());

describe("Admin -> Market data", () => {
  it("lists what is stored per capture and where it came from", async () => {
    render(<AdminMarketDataPage />);
    expect(await screen.findByText("meesho")).toBeTruthy();
    expect(screen.getByText("manual upload")).toBeTruthy();
    expect(screen.getByText("480")).toBeTruthy();
  });

  it("uploads a file and shows what was saved and which lines were left out", async () => {
    vi.mocked(uploadMarketListings).mockResolvedValue({
      filename: "week.csv", read: 42, inserted: 40, already_stored: 0, duplicates: 0, rejected: 2,
      errors: [{ line: 7, message: "price is empty" }, { line: 9, message: "rating must be 0 to 5: '9'" }],
      captures: [{ marketplace: "meesho", country: "IN", captured_on: "2026-10-27", rows: 40 }],
    });
    render(<AdminMarketDataPage />);
    const file = new File(["marketplace,country\n"], "week.csv", { type: "text/csv" });
    fireEvent.change(await screen.findByLabelText("Market data file"), { target: { files: [file] } });
    await screen.findByText("meesho");
    vi.mocked(listMarketCaptures).mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Upload/ }));
    await waitFor(() => expect(uploadMarketListings).toHaveBeenCalledWith("tok", file));
    expect(await screen.findByText(/42 rows read, 40 saved, 2 left out/)).toBeTruthy();
    expect(screen.getByText("line 7: price is empty")).toBeTruthy();
    expect(listMarketCaptures).toHaveBeenCalledTimes(1); // reloaded after the upload
  });
});
