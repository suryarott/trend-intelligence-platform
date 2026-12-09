import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getGoogleTop: vi.fn(), updateMyOrganization: vi.fn() };
});

import { ApiError, getGoogleTop, type GoogleRank, updateMyOrganization } from "@/lib/api";
import { featureLabel, googleCell, GoogleTopList, WebsiteSetting } from "@/components/GoogleRanks";

afterEach(() => { vi.clearAllMocks(); });

const g = (over: Partial<GoogleRank> = {}): GoogleRank => ({
  status: "ranked", captured_on: "2026-12-09", rank: 3, position: 5, url: "https://example.com/mat", depth: 30, before_on: "2026-12-02",
  rank_before: 12, change: 9, features: [], ...over,
});

describe("the Google cell", () => {
  it("shows the place and the move, and never rank 0", () => {
    expect(googleCell(g())).toBe("#3 ▲9");
    expect(googleCell(g({ change: -2 }))).toBe("#3 ▼2");
    expect(googleCell(g({ rank: null, status: "not_found", change: null }))).toBe("Not in top 30");
    expect(googleCell(null)).toBe("Not read yet");
    expect(featureLabel("ai_overview")).toBe("AI overview");
    expect(featureLabel("knowledge_graph")).toBe("knowledge graph");
  });
});

describe("the website setting", () => {
  it("adds a website and explains a refusal", async () => {
    vi.mocked(updateMyOrganization).mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    vi.mocked(updateMyOrganization).mockResolvedValueOnce({} as never);
    const onSaved = vi.fn();
    render(<WebsiteSetting token="t" website={null} googleOn={false} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: "Add your website" }));
    fireEvent.change(screen.getByLabelText("Your website"), { target: { value: " https://www.example.com/shop " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Only an admin of your organization/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(updateMyOrganization).toHaveBeenLastCalledWith("t", { website_domain: "https://www.example.com/shop" });
  });

  it("says when the paid Google read is off", () => {
    render(<WebsiteSetting token="t" website="example.com" googleOn={false} onSaved={vi.fn()} />);
    expect(screen.getByText("example.com")).toBeTruthy();
    expect(screen.getByText(/paid Google option is switched on/)).toBeTruthy();
  });
});

describe("who ranks on Google", () => {
  it("lists page 1 with the client's site marked and what else is on the page", async () => {
    vi.mocked(getGoogleTop).mockResolvedValue({
      phrase: "cork mat", captured_on: "2026-12-09", depth: 30, features: ["ai_overview", "people_also_ask"],
      results: [
        { rank: 1, position: 3, domain: "rival.com", url: "https://rival.com/a", title: "Rival mats", mine: false },
        { rank: 2, position: 4, domain: "www.example.com", url: "https://www.example.com/mat", title: "Our mat", mine: true },
      ],
      mine: { rank: 2, position: 4, domain: "www.example.com", url: "https://www.example.com/mat", title: "Our mat", mine: true },
    });
    render(<GoogleTopList token="t" phrase="cork mat" />);
    expect(await screen.findByText("Rival mats")).toBeTruthy();
    expect(screen.getByText("you")).toBeTruthy();
    expect(screen.getByText(/Also on the page: AI overview, People also ask/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Rival mats" }).getAttribute("rel")).toContain("noopener");
  });

  it("says when the site is not in the results or the phrase is not read", async () => {
    vi.mocked(getGoogleTop).mockResolvedValueOnce({ phrase: "x", captured_on: "2026-12-09", depth: 30, features: [], results: [], mine: null });
    render(<GoogleTopList token="t" phrase="x" />);
    expect(await screen.findByText(/not in Google's top 30/)).toBeTruthy();
  });
});
