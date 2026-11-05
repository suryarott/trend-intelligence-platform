import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/team" }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
const session = { accessToken: "t", organizationId: "o", role: "client_admin", userEmail: "me@example.com" };
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getTeam: vi.fn(), createInvite: vi.fn(), revokeInvite: vi.fn(), changeMemberRole: vi.fn(), removeMember: vi.fn(), restoreMember: vi.fn() };
});

import { changeMemberRole, createInvite, getTeam, removeMember, restoreMember, type TeamMember } from "@/lib/api";
import TeamPage from "@/app/team/page";

afterEach(() => vi.clearAllMocks());

describe("the team page", () => {
  it("lists members and open invites, and shows a new invite's link once when email is not set up", async () => {
    vi.mocked(getTeam).mockResolvedValue({
      members: [{ id: "u1", email: "me@example.com", role: "client_admin", status: "active", joined_at: "2026-10-01T00:00:00Z", you: true }],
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

  const member = (over: Partial<TeamMember>): TeamMember => ({ id: "u", email: "x@example.com", role: "viewer", status: "active", joined_at: "2026-10-01T00:00:00Z", you: false, ...over });
  const team = (members: TeamMember[]) => ({ members, invites: [] });

  it("lets an admin change another member's role and remove them after a second click, but never themselves", async () => {
    vi.mocked(getTeam).mockResolvedValue(team([member({ id: "u1", email: "me@example.com", role: "client_admin", you: true }), member({ id: "u2", email: "ann@example.com" })]));
    vi.mocked(changeMemberRole).mockResolvedValue(member({ id: "u2", role: "client_manager" }));
    vi.mocked(removeMember).mockResolvedValue(member({ id: "u2", status: "removed" }));
    const { container } = render(<TeamPage />);
    await screen.findByText("ann@example.com");
    const mine = container.querySelector('[data-member="me@example.com"]') as HTMLElement;
    expect(mine.querySelector("select")).toBeNull(); // no control over your own access
    expect(mine.textContent).toContain("(you)");
    fireEvent.change(screen.getByLabelText("Role of ann@example.com"), { target: { value: "client_manager" } });
    await waitFor(() => expect(vi.mocked(changeMemberRole)).toHaveBeenCalledWith("t", "u2", "client_manager"));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(vi.mocked(removeMember)).not.toHaveBeenCalled(); // the first click only asks
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(vi.mocked(removeMember)).toHaveBeenCalledWith("t", "u2"));
  });

  it("lists removed members apart with Restore, and shows the API's refusal", async () => {
    vi.mocked(getTeam).mockResolvedValue(team([member({ id: "u1", email: "me@example.com", role: "client_admin", you: true }), member({ id: "u3", email: "gone@example.com", status: "removed" })]));
    const { ApiError } = await import("@/lib/api");
    vi.mocked(restoreMember).mockRejectedValue(new ApiError(409, "Your organisation needs at least one admin: make someone else an admin first."));
    render(<TeamPage />);
    expect(await screen.findByText("Removed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(vi.mocked(restoreMember)).toHaveBeenCalledWith("t", "u3"));
    expect(await screen.findByText(/needs at least one admin/)).toBeTruthy();
  });

  it("shows no member controls to someone who is no longer an admin, whatever their session says", async () => {
    vi.mocked(getTeam).mockResolvedValue(team([member({ id: "u1", email: "me@example.com", role: "viewer", you: true }), member({ id: "u2", email: "ann@example.com" })]));
    render(<TeamPage />);
    await screen.findByText("ann@example.com");
    expect(screen.queryByLabelText("Role of ann@example.com")).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByText("Invite a colleague")).toBeNull();
  });
});
