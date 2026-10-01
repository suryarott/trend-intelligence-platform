"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { SignIn, useAuth, useUser } from "@clerk/nextjs";
import { login, ApiError } from "@/lib/api";
import { setSession } from "@/lib/session";
import { ADMIN_ROLES } from "@/lib/nav";
import { GlassCard } from "@/components/GlassCard";
import { AlertCircle } from "lucide-react";

// Input background/text color is themed via ClerkProvider's `variables`
// (components/Providers.tsx), not here — a Tailwind class on
// `formFieldInput` doesn't reach the actual <input> node Clerk renders,
// only a wrapper around it (confirmed 2026-09-26 chasing the white-on-
// white input text bug), so this only covers elements that class
// overrides genuinely do reach.
const clerkAppearance = {
  elements: {
    rootBox: "w-full",
    card: "bg-transparent shadow-none p-0 w-full",
    headerTitle: "hidden",
    headerSubtitle: "hidden",
    socialButtonsBlockButton: "border border-white/[0.1] hover:bg-white/[0.06] text-white",
    dividerLine: "bg-white/[0.1]",
    dividerText: "text-white/40",
    formButtonPrimary:
      "bg-gradient-to-r from-teal-400 to-indigo-500 text-slate-950 hover:opacity-90 shadow-lg shadow-teal-500/20",
    footerActionText: "text-white/40",
    footerActionLink: "text-teal-400 hover:underline",
    identityPreviewText: "text-white/70",
    identityPreviewEditButton: "text-teal-400",
  },
};

export default function LoginPage() {
  const router = useRouter();
  const { isLoaded, isSignedIn, getToken, signOut } = useAuth();
  const { user } = useUser();
  const [error, setError] = useState<string | null>(null);
  const [bridging, setBridging] = useState(false);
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
      try {
        const token = await getToken();
        if (!token) throw new Error("Could not get a session token from Clerk");
        const session = await login(token);
        setSession({
          accessToken: session.access_token,
          organizationId: session.organization_id,
          role: session.role,
          userEmail: user?.primaryEmailAddress?.emailAddress,
        });
        // Platform admins (created by apps/api/scripts/create_platform_admin.py)
        // sign in here too on real deployments; /admin/login is local-only.
        router.push(ADMIN_ROLES.has(session.role) ? "/admin" : "/");
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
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
  }, [isLoaded, isSignedIn, getToken, user, router, signOut]);

  return (
    <div className="min-h-screen animated-gradient-bg flex items-center justify-center p-4 relative overflow-hidden">
      {/* Dynamic Background Glows */}
      <div className="absolute top-1/4 left-1/3 -translate-x-1/2 -translate-y-1/2 w-96 h-96 bg-teal-500/10 rounded-full blur-3xl pointer-events-none" />
      <div className="absolute bottom-1/4 right-1/3 translate-x-1/2 translate-y-1/2 w-96 h-96 bg-indigo-500/10 rounded-full blur-3xl pointer-events-none" />

      <div className="w-full max-w-md space-y-6 relative z-10 animate-fade-in">
        {/* Brand Header */}
        <div className="text-center space-y-2">
          <div className="inline-flex items-center justify-center h-12 w-12 rounded-2xl bg-gradient-to-tr from-teal-400 to-indigo-600 p-[1px] shadow-xl shadow-teal-500/20 mb-2">
            <div className="h-full w-full rounded-2xl bg-[#06080f] flex items-center justify-center">
              <span className="font-mono font-black text-transparent bg-clip-text bg-gradient-to-r from-teal-400 to-indigo-400 text-xl">
                N
              </span>
            </div>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Sign In to Nexsys</h1>
          <p className="text-xs text-white/50">
            Autonomous Trend Intelligence & Market Signal Detection
          </p>
        </div>

        {/* Login Card */}
        <GlassCard variant="glow" className="p-8 border-white/[0.12] space-y-6">
          {error && (
            <div className="flex items-center gap-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {!isLoaded ? null : bridging || isSignedIn ? (
            // The real, deeper bug found 2026-09-26, on top of the
            // fallbackRedirectUrl issue: Clerk's <SignIn/> refuses to
            // render at all while a session already exists ("The
            // <SignIn/> component cannot render when a user is already
            // signed in... redirecting to the afterSignIn URL instead"
            // — logged by Clerk itself, dev-mode only). That redirect
            // happens inside <SignIn/>'s OWN child-component effect,
            // which React runs before this page's bridge effect above —
            // so every time a stale Clerk session was already active on
            // load (e.g. left over from a prior failed attempt), Clerk
            // won that race and navigated away before our bridge effect
            // ever got to call our backend at all. Zero real accounts
            // had ever actually reached the backend because of this —
            // confirmed by querying the database directly, not guessed.
            // Fix: never mount <SignIn/> once isSignedIn is true, so its
            // internal guard has nothing to trigger on — our own effect
            // (unconditional, always present on this page regardless of
            // what's rendered) is then the only thing driving the
            // bridge, with nothing racing it.
            <p className="text-center text-sm text-white/60 py-8">Signing you in…</p>
          ) : (
            <SignIn routing="hash" signUpUrl="/signup" appearance={clerkAppearance} />
          )}
        </GlassCard>

        {/* Footer */}
        <p className="text-center text-xs text-white/40">
          Need a workspace?{" "}
          <Link href="/signup" className="text-teal-400 hover:underline font-medium">
            Register Organization
          </Link>
        </p>
        <p className="text-center text-xs text-white/30">
          Platform admin?{" "}
          <Link href="/admin/login" className="text-white/50 hover:text-white hover:underline font-medium">
            Sign in here
          </Link>
        </p>
      </div>
    </div>
  );
}
