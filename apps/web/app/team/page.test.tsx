import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/team" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const session = { accessToken: "t", organizationId: "o", role: "client_admin", userEmail: "me@example.com" };
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getTeam: vi.fn(), createInvite: vi.fn(), revokeInvite: vi.fn() };
});

import { createInvite, getTeam } from "@/lib/api";
import TeamPage from "@/app/team/page";

afterEach(() => vi.clearAllMocks());

describe("the team page", () => {
  it("lists members and open invites, and shows a new invite's link once when email is not set up", async () => {
    vi.mocked(getTeam).mockResolvedValue({
      members: [{ email: "me@example.com", role: "client_admin", status: "active", joined_at: "2026-10-01T00:00:00Z" }],
      invites: [{ id: "i1", email: "old@example.com", role: "viewer", created_at: "2026-10-20T00:00:00Z", expires_at: "2026-11-03T00:00:00Z" }],
    });
    vi.mocked(createInvite).mockResolvedValue({ id: "i2", email: "new@example.com", role: "client_manager", created_at: "", expires_at: "",
      link: "https://app.example.com/signup?invite=abc", emailed: false });
    render(<TeamPage />);
    expect(await screen.findByText("me@example.com")).toBeTruthy();
    expect(screen.getByText("old@example.com")).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText("name@company.com"), { target: { value: "new@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: /Send invite/ }));
    await waitFor(() => expect(vi.mocked(createInvite)).toHaveBeenCalledWith("t", "new@example.com", "client_manager"));
    expect(await screen.findByText("https://app.example.com/signup?invite=abc")).toBeTruthy();
    expect(screen.getByText(/send new@example.com this link yourself/)).toBeTruthy();
  });
});
