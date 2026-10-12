/**
 * The sign-in bridge keeps clients and platform admins apart: each sign-in page accepts only its own kind of
 * account. Reported 2026-10-05 as "client sign-in redirects to the admin console", which happened when an admin's
 * Clerk session was still alive in the browser. The fix (the page refuses the wrong kind and offers to switch
 * account) is proved here, with the Clerk and API calls faked.
 */
import { renderHook, waitFor, act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const signOut = vi.fn(() => Promise.resolve());
const getToken = vi.fn(() => Promise.resolve("clerk-token"));
let clerkEmail = "someone@example.com";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, isSignedIn: true, getToken, signOut }),
  useUser: () => ({ user: { primaryEmailAddress: { emailAddress: clerkEmail } } }),
}));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, login: vi.fn() };
});

import { ApiError, login } from "@/lib/api";
import { getSession, setSession } from "@/lib/session";
import { useClerkBridge } from "@/lib/useClerkBridge";

const loginMock = vi.mocked(login);
const session = (role: string) => ({ access_token: "app-token", organization_id: "org-1", role });

beforeEach(() => {
  push.mockClear();
  signOut.mockClear();
  getToken.mockClear();
  loginMock.mockReset();
  clerkEmail = "someone@example.com";
});

describe("client sign-in page", () => {
  it("lets a client in and goes to the dashboard", async () => {
    loginMock.mockResolvedValue(session("client_admin"));
    renderHook(() => useClerkBridge("client"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
    expect(getSession()).toMatchObject({ accessToken: "app-token", role: "client_admin" });
  });

  it("does NOT send a platform admin to the admin console: it refuses and offers to switch account", async () => {
    clerkEmail = "admin@example.com";
    loginMock.mockResolvedValue(session("super_admin"));
    const { result } = renderHook(() => useClerkBridge("client"));
    await waitFor(() => expect(result.current.wrongAccount).toEqual({ email: "admin@example.com", reason: "is_admin" }));
    expect(push).not.toHaveBeenCalled();
    expect(getSession()).toBeNull(); // no session is created for the wrong kind of account
    expect(signOut).not.toHaveBeenCalled(); // and the person is not silently signed out either
  });

  it("sends a Clerk account that has no workspace yet to create one", async () => {
    loginMock.mockRejectedValue(new ApiError(404, "No account"));
    renderHook(() => useClerkBridge("client"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/signup"));
  });

  it("signs back out and shows the reason when sign-in fails for any other reason", async () => {
    loginMock.mockRejectedValue(new ApiError(403, "This organization is suspended. Please contact support."));
    const { result } = renderHook(() => useClerkBridge("client"));
    await waitFor(() => expect(result.current.error).toContain("suspended"));
    expect(signOut).toHaveBeenCalledTimes(1);
    expect(push).not.toHaveBeenCalled();
  });
});

describe("admin sign-in page", () => {
  it("lets a platform admin in and goes to the admin console", async () => {
    loginMock.mockResolvedValue(session("platform_admin"));
    renderHook(() => useClerkBridge("admin"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/admin"));
    expect(getSession()).toMatchObject({ role: "platform_admin" });
  });

  it("refuses a client account", async () => {
    loginMock.mockResolvedValue(session("client_manager"));
    const { result } = renderHook(() => useClerkBridge("admin"));
    await waitFor(() => expect(result.current.wrongAccount?.reason).toBe("is_client"));
    expect(push).not.toHaveBeenCalled();
    expect(getSession()).toBeNull();
  });

  it("says an unknown account is not a platform admin (and never offers to create one)", async () => {
    loginMock.mockRejectedValue(new ApiError(404, "No account"));
    const { result } = renderHook(() => useClerkBridge("admin"));
    await waitFor(() => expect(result.current.wrongAccount?.reason).toBe("no_admin"));
    expect(push).not.toHaveBeenCalled();
  });
});

describe("an earlier app session", () => {
  const stale = { accessToken: "old-client", organizationId: "old-org", role: "client_admin" };

  it("is dropped when the admin page finds no admin account (it used to keep showing the old client workspace)", async () => {
    setSession(stale);
    loginMock.mockRejectedValue(new ApiError(404, "No account"));
    const { result } = renderHook(() => useClerkBridge("admin"));
    await waitFor(() => expect(result.current.wrongAccount?.reason).toBe("no_admin"));
    expect(getSession()).toBeNull();
  });

  it("is dropped when the account is the wrong kind", async () => {
    setSession(stale);
    loginMock.mockResolvedValue(session("client_manager"));
    const { result } = renderHook(() => useClerkBridge("admin"));
    await waitFor(() => expect(result.current.wrongAccount?.reason).toBe("is_client"));
    expect(getSession()).toBeNull();
  });

  it("is replaced by the new login", async () => {
    setSession(stale);
    loginMock.mockResolvedValue(session("platform_admin"));
    renderHook(() => useClerkBridge("admin"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/admin"));
    expect(getSession()).toMatchObject({ accessToken: "app-token", role: "platform_admin" });
  });
});

describe("switching account", () => {
  it("ends the Clerk session and clears the app session so the sign-in form comes back", async () => {
    clerkEmail = "admin@example.com";
    loginMock.mockResolvedValue(session("super_admin"));
    setSession({ accessToken: "old", organizationId: "o", role: "client_admin" });
    const { result } = renderHook(() => useClerkBridge("client"));
    await waitFor(() => expect(result.current.wrongAccount).not.toBeNull());
    await act(async () => {
      await result.current.switchAccount();
    });
    expect(signOut).toHaveBeenCalledTimes(1);
    expect(getSession()).toBeNull();
    expect(result.current.wrongAccount).toBeNull();
  });
});
