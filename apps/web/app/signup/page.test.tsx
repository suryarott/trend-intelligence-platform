import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const signOut = vi.fn(() => Promise.resolve());
let signedIn = true;

vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("next/link", () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }));
vi.mock("@clerk/nextjs", () => ({
  SignUp: () => <div data-testid="clerk-sign-up" />,
  useAuth: () => ({ isLoaded: true, isSignedIn: signedIn, getToken: () => Promise.resolve("t"), signOut }),
  useUser: () => ({ user: { primaryEmailAddress: { emailAddress: "owner@example.com" } } }),
}));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, signup: vi.fn() };
});

import type React from "react";
import { ApiError, signup } from "@/lib/api";
import { getSession, setSession } from "@/lib/session";
import SignupPage from "@/app/signup/page";

beforeEach(() => {
  push.mockClear();
  signOut.mockClear();
  vi.mocked(signup).mockReset();
  signedIn = true;
});

describe("creating the organization", () => {
  it("has a Back button that signs the person out so they can use a different account", async () => {
    setSession({ accessToken: "stale", organizationId: "o", role: "client_admin" });
    render(<SignupPage />);
    expect(screen.getByText("owner@example.com")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Back/ }));
    await waitFor(() => expect(signOut).toHaveBeenCalledTimes(1));
    expect(getSession()).toBeNull();
    expect(push).not.toHaveBeenCalled();
    expect(vi.mocked(signup)).not.toHaveBeenCalled(); // going back never creates an organization
  });

  it("creates the organization and continues to onboarding", async () => {
    vi.mocked(signup).mockResolvedValue({ access_token: "app", organization_id: "org-9", role: "client_admin" });
    render(<SignupPage />);
    await userEvent.type(screen.getByPlaceholderText("Apex Consumer Brands"), "Nexsys Test Co");
    await userEvent.click(screen.getByRole("button", { name: /Create Organization/ }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/onboarding"));
    expect(vi.mocked(signup)).toHaveBeenCalledWith("t", "Nexsys Test Co", "owner@example.com", undefined);
    expect(getSession()).toMatchObject({ organizationId: "org-9" });
  });

  it("joins the inviting team through an invite link, with no organization name to type", async () => {
    window.history.pushState({}, "", "/signup?invite=tok123");
    try {
      vi.mocked(signup).mockResolvedValue({ access_token: "app", organization_id: "org-7", role: "viewer" });
      render(<SignupPage />);
      expect(await screen.findByText(/You were invited to join a team/)).toBeTruthy();
      expect(screen.queryByPlaceholderText("Apex Consumer Brands")).toBeNull();
      await userEvent.click(screen.getByRole("button", { name: /Join team/ }));
      await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
      expect(vi.mocked(signup)).toHaveBeenCalledWith("t", null, "owner@example.com", "tok123");
    } finally {
      window.history.pushState({}, "", "/");
    }
  });

  it("shows the reason when the email is already registered", async () => {
    vi.mocked(signup).mockRejectedValue(new ApiError(409, "That email already has a workspace."));
    render(<SignupPage />);
    await userEvent.type(screen.getByPlaceholderText("Apex Consumer Brands"), "Dup Co");
    await userEvent.click(screen.getByRole("button", { name: /Create Organization/ }));
    expect(await screen.findByText("That email already has a workspace.")).toBeTruthy();
    expect(push).not.toHaveBeenCalled();
  });

  it("shows the Clerk account form (and no Back button) before anyone is signed in", () => {
    signedIn = false;
    render(<SignupPage />);
    expect(screen.getByTestId("clerk-sign-up")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Back/ })).toBeNull();
  });
});
