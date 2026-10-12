/**
 * Reported 2026-10-12: signing in on /admin/login ended on the client /signup page. Clerk's default after sign-in is
 * "/", which the client dashboard bounced to /login, where the client bridge found no workspace. Each sign-in page
 * now tells Clerk to stay on itself, so only its own bridge handles the sign-in.
 */
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const signInProps = vi.fn();

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, isSignedIn: false, getToken: vi.fn(), signOut: vi.fn() }),
  useUser: () => ({ user: null }),
  SignIn: (props: Record<string, unknown>) => {
    signInProps(props);
    return null;
  },
}));

import { SignInPage } from "@/components/SignInPage";

describe("sign-in pages keep the sign-in on their own page", () => {
  it("admin page returns to /admin/login", () => {
    render(<SignInPage audience="admin" />);
    expect(signInProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ forceRedirectUrl: "/admin/login", signUpForceRedirectUrl: "/admin/login" }),
    );
  });

  it("client page returns to /login", () => {
    render(<SignInPage audience="client" />);
    expect(signInProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ forceRedirectUrl: "/login", signUpForceRedirectUrl: "/login" }),
    );
  });
});
