import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/admin/creators" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const sessionMock = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "platform_admin" }, ready: true })); // one object, as the real hook keeps it
vi.mock("@/lib/session", () => ({ useRequireSession: () => sessionMock }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listTrackedCreators: vi.fn(), addTrackedCreator: vi.fn(), setTrackedCreatorStatus: vi.fn() };
});

import { addTrackedCreator, ApiError, listTrackedCreators, setTrackedCreatorStatus, type TrackedCreator } from "@/lib/api";
import AdminCreatorsPage from "@/app/admin/creators/page";

const creator = (over: Partial<TrackedCreator> = {}): TrackedCreator => ({
  id: "c1", platform: "TikTok", handle: "simplysalfinds", name: "Simply Sal Finds", followers: 3_100_000, profile_url: "https://www.tiktok.com/@simplysalfinds",
  selling_signals: ["shopping words in bio"], status: "pending", source: "discovery", added_at: "2026-10-14T00:00:00Z", last_tracked_on: null, ...over,
});

beforeEach(() => vi.mocked(listTrackedCreators).mockResolvedValue({ counts: { pending: 1, approved: 4, rejected: 2 }, creators: [creator()] }));
afterEach(() => vi.clearAllMocks());

describe("Admin -> Creators", () => {
  it("lists the creators waiting for review with their audience and why they sell, and counts each status", async () => {
    render(<AdminCreatorsPage />);
    expect(await screen.findByText("Simply Sal Finds")).toBeTruthy();
    expect(screen.getByText("3.1M")).toBeTruthy();
    expect(screen.getByText("shopping words in bio")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Tracked (4)" })).toBeTruthy();
    expect(listTrackedCreators).toHaveBeenCalledWith("tok", { status: "pending", platform: undefined });
  });

  it("tracks or rejects a creator and reloads, and filters by status and platform", async () => {
    vi.mocked(setTrackedCreatorStatus).mockResolvedValue(creator({ status: "approved" }));
    render(<AdminCreatorsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Track simplysalfinds" }));
    await waitFor(() => expect(setTrackedCreatorStatus).toHaveBeenCalledWith("tok", "c1", "approved"));
    // The buttons stay disabled until the save and the reload finish: a click before then is ignored (flaky on slow CI).
    const reject = screen.getByRole("button", { name: "Reject simplysalfinds" }) as HTMLButtonElement;
    await waitFor(() => expect(reject.disabled).toBe(false));
    fireEvent.click(reject);
    await waitFor(() => expect(setTrackedCreatorStatus).toHaveBeenCalledWith("tok", "c1", "rejected"));
    fireEvent.click(screen.getByRole("button", { name: /Rejected/ }));
    fireEvent.change(screen.getByLabelText("Filter by platform"), { target: { value: "YouTube" } });
    await waitFor(() => expect(listTrackedCreators).toHaveBeenLastCalledWith("tok", { status: "rejected", platform: "YouTube" }));
  });

  it("adds a creator by profile address and says when it will be read, or shows why it was refused", async () => {
    vi.mocked(addTrackedCreator).mockResolvedValue(creator({ platform: "Instagram", handle: "teresalaucar", status: "approved", source: "admin" }));
    render(<AdminCreatorsPage />);
    fireEvent.change(await screen.findByLabelText("New creator platform"), { target: { value: "Instagram" } });
    fireEvent.change(screen.getByLabelText("New creator profile"), { target: { value: " https://www.instagram.com/teresalaucar/ " } });
    fireEvent.click(screen.getByRole("button", { name: /Add creator/ }));
    await waitFor(() => expect(addTrackedCreator).toHaveBeenCalledWith("tok", { platform: "Instagram", profile: "https://www.instagram.com/teresalaucar/", name: undefined }));
    expect(await screen.findByText(/@teresalaucar on Instagram is tracked from the next weekly run/)).toBeTruthy();

    vi.mocked(addTrackedCreator).mockRejectedValue(new ApiError(422, "Enter a YouTube profile address (https://www.youtube.com/@channel)."));
    fireEvent.change(screen.getByLabelText("New creator profile"), { target: { value: "UC123" } });
    fireEvent.click(screen.getByRole("button", { name: /Add creator/ }));
    expect(await screen.findByText(/Enter a YouTube profile address/)).toBeTruthy();
  });
});
