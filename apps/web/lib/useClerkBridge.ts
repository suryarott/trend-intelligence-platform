"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth, useUser } from "@clerk/nextjs";
import { login, ApiError } from "@/lib/api";
import { clearSession, setSession } from "@/lib/session";
import { ADMIN_ROLES } from "@/lib/nav";

export type Audience = "client" | "admin";

/** Why a signed-in Clerk account was not let in on this sign-in page. */
export type WrongAccount = { email: string; reason: "is_admin" | "is_client" | "no_admin" };

/**
 * Turns a Clerk sign-in into this app's own session (POST /auth/login), for
 * one kind of user: `client` or `admin`. The two sign-in pages share this
 * and each refuses the other kind's account: before, one page let anyone in,
 * and Clerk's session outlived "Sign out", so testing as a client in the
 * browser you had used as admin signed you straight back in as admin.
 *
 * An account of the wrong kind gets no app session and is NOT signed out
 * automatically; `wrongAccount` is set so the page can offer a choice.
 */
export function useClerkBridge(audience: Audience) {
  const router = useRouter();
  const { isLoaded, isSignedIn, getToken, signOut } = useAuth();
  const { user } = useUser();
  const [error, setError] = useState<string | null>(null);
  const [bridging, setBridging] = useState(false);
  const [wrongAccount, setWrongAccount] = useState<WrongAccount | null>(null);
  const bridgedRef = useRef(false);

  // Resetting this the moment isSignedIn flips back to false — rather
  // than optimistically inside the catch block below — is the fix for a
  // real bug found 2026-09-26: signOut() is async, and isSignedIn can
  // still read true for one or more renders while it's in flight. The
  // effect below depends on isSignedIn, but getToken/signOut/user/router
  // are new references from Clerk/Next on every render — so any
  // re-render while still (transiently) signed in re-ran the effect,
  // and resetting the ref eagerly let it re-enter and retry
  // automatically, hammering POST /auth/login in a tight loop instead of
  // making one attempt and waiting for the user's next real action.
  useEffect(() => {
    if (!isSignedIn) bridgedRef.current = false;
  }, [isSignedIn]);

  useEffect(() => {
    if (!isLoaded || !isSignedIn || bridgedRef.current) return;
    bridgedRef.current = true;

    (async () => {
      setBridging(true);
      setError(null);
      // A sign-in is happening, so any earlier app session is stale. Left in
      // place, a refused or failed sign-in kept showing the previous login
      // (an old client workspace under an admin's Clerk account).
      clearSession();
      const email = user?.primaryEmailAddress?.emailAddress ?? "this account";
      try {
        const token = await getToken();
        if (!token) throw new Error("Could not get a session token from Clerk");
        const session = await login(token);
        const isAdmin = ADMIN_ROLES.has(session.role);
        if (isAdmin !== (audience === "admin")) {
          setWrongAccount({ email, reason: isAdmin ? "is_admin" : "is_client" });
          return;
        }
        setSession({
          accessToken: session.access_token,
          organizationId: session.organization_id,
          role: session.role,
          userEmail: user?.primaryEmailAddress?.emailAddress,
        });
        router.push(audience === "admin" ? "/admin" : "/");
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          if (audience === "admin") {
            setWrongAccount({ email, reason: "no_admin" });
            return;
          }
          // A real Clerk account with no workspace on this deployment yet
          // (e.g. first used on another environment sharing the Clerk
          // app). Signing out here was a dead end: /signup then rejected
          // the email as taken. /signup's step 2 creates the workspace
          // for this same signed-in identity.
          router.push("/signup");
          return;
        }
        setError(err instanceof Error ? err.message : "Failed to sign in.");
        // Any other failure: sign back out rather than leaving a
        // signed-in-but-unusable state. bridgedRef is deliberately NOT
        // reset here — the effect above does that only once Clerk
        // confirms isSignedIn is actually false.
        await signOut();
      } finally {
        setBridging(false);
      }
    })();
  }, [isLoaded, isSignedIn, getToken, user, router, signOut, audience]);

  /** Ends the Clerk session too, so the sign-in form comes back. */
  const switchAccount = async () => {
    clearSession();
    setWrongAccount(null);
    await signOut();
  };

  return { isLoaded, isSignedIn, bridging, error, wrongAccount, switchAccount };
}
