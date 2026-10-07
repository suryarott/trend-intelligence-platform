import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PlatformSwitch } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listAdminSwitches: vi.fn(), setAdminSwitch: vi.fn() };
});

import { ApiError, listAdminSwitches, setAdminSwitch } from "@/lib/api";
import { PlatformSwitches } from "@/components/PlatformSwitches";

const list = vi.mocked(listAdminSwitches);
const set = vi.mocked(setAdminSwitch);
const sw = (over: Partial<PlatformSwitch> = {}): PlatformSwitch => ({ name: "onboarding_analysis", label: "Upload analysis", enabled: true, updated_at: null, ...over });

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("PlatformSwitches", () => {
  it("asks for a second click before switching off, then shows what off means", async () => {
    list.mockResolvedValue([sw()]);
    set.mockResolvedValue(sw({ enabled: false, updated_at: new Date().toISOString() }));
    render(<PlatformSwitches token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
    expect(set).not.toHaveBeenCalled(); // one click only asks
    fireEvent.click(screen.getByRole("button", { name: "Yes, switch off" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("t", "onboarding_analysis", false));
    expect(await screen.findByText(/no new analysis starts for any client/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Switch on" })).toBeTruthy();
  });

  it("cancelling the second click changes nothing, and switching on needs no confirmation", async () => {
    list.mockResolvedValue([sw()]);
    render(<PlatformSwitches token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Switch off" })).toBeTruthy();
    expect(set).not.toHaveBeenCalled();
    cleanup();

    list.mockResolvedValue([sw({ enabled: false })]);
    set.mockResolvedValue(sw());
    render(<PlatformSwitches token="t2" />);
    fireEvent.click(await screen.findByRole("button", { name: "Switch on" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("t2", "onboarding_analysis", true));
  });

  it("shows the server's message when a change is refused and keeps the switch as it was", async () => {
    list.mockResolvedValue([sw()]);
    set.mockRejectedValue(new ApiError(403, "Forbidden"));
    render(<PlatformSwitches token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Switch off" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, switch off" }));
    expect(await screen.findByText("Forbidden")).toBeTruthy();
    expect(screen.queryByText(/no new analysis starts/)).toBeNull();
  });
});
