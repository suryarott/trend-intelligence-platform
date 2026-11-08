"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { SignUp, useAuth, useUser } from "@clerk/nextjs";
import { signup, ApiError } from "@/lib/api";
import { clearSession, setSession } from "@/lib/session";
import { GlassCard } from "@/components/GlassCard";
import { ArrowLeft, ArrowRight, AlertCircle, Building2 } from "lucide-react";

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
  },
};

export default function SignupPage() {
  const router = useRouter();
  const { isLoaded, isSignedIn, getToken, signOut } = useAuth();
  const { user } = useUser();
  const [organizationName, setOrganizationName] = useState("");
  // An invite link (/signup?invite=...) joins the inviting organisation: no organisation name to type.
  const [inviteToken, setInviteToken] = useState<string | null>(null);
  useEffect(() => {
    setInviteToken(new URLSearchParams(window.location.search).get("invite"));
  }, []);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  /** Back from the organization-name step: ends the Clerk session so the account form comes back, and the
   *  person can register with a different email (or go to sign-in) instead of being stuck at this step. */
  async function handleBack() {
    setError(null);
    clearSession();
    await signOut();
  }

  async function handleCreateWorkspace(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const token = await getToken();
      if (!token) throw new Error("Could not get a session token from Clerk");
      const email = user?.primaryEmailAddress?.emailAddress;
      const session = await signup(token, inviteToken ? null : organizationName, email, inviteToken ?? undefined);
      setSession({
        accessToken: session.access_token,
        organizationId: session.organization_id,
        role: session.role,
        userEmail: email,
      });
      router.push(inviteToken ? "/" : "/onboarding");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "Failed to create workspace.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen animated-gradient-bg flex items-center justify-center p-4 relative overflow-hidden">
      <div className="w-full max-w-md space-y-6 relative z-10 animate-fade-in">
        <div className="text-center space-y-2">
          <div className="inline-flex items-center justify-center h-12 w-12 rounded-2xl bg-gradient-to-tr from-teal-400 to-indigo-600 p-[1px] shadow-xl shadow-teal-500/20 mb-2">
            <div className="h-full w-full rounded-2xl bg-surface-base flex items-center justify-center">
              <span className="font-mono font-black text-transparent bg-clip-text bg-gradient-to-r from-teal-400 to-indigo-400 text-xl">
                N
              </span>
            </div>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Create Nexsys Workspace</h1>
          <p className="text-xs text-white/50">
            Configure your enterprise tenant for autonomous trend intelligence
          </p>
        </div>

        <GlassCard variant="glow" className="p-8 border-white/[0.12] space-y-6">
          {!isLoaded ? null : !isSignedIn ? (
            // Step 1 — create the real account via Clerk. Organization
            // name comes after (step 2 below), once we actually have a
            // verified identity to attach it to. fallbackRedirectUrl
            // (kept as this same page) is the fix for a real bug found
            // 2026-09-26 — see app/login/page.tsx's identical comment:
            // without it, Clerk's own default post-auth redirect to "/"
            // fires immediately after email verification, unmounting
            // this page before step 2 (the org-name form right below)
            // ever gets a chance to render.
            <SignUp routing="hash" signInUrl="/login" fallbackRedirectUrl={inviteToken ? `/signup?invite=${encodeURIComponent(inviteToken)}` : "/signup"} appearance={clerkAppearance} />
          ) : (
            // Step 2 — same identity Clerk just verified, now create this
            // platform's own tenant (org) for it via POST /auth/signup.
            <form onSubmit={handleCreateWorkspace} className="space-y-4">
              <p className="text-xs text-white/50">
                Signed in as{" "}
                <span className="text-white/80 font-mono">{user?.primaryEmailAddress?.emailAddress}</span>
              </p>
              {inviteToken ? (
                <p className="text-sm text-white/70">You were invited to join a team. Continue to join it with this account.</p>
              ) : (
              <div>
                <label className="block text-xs font-mono uppercase tracking-wider text-white/60 mb-2">
                  Organization Name
                </label>
                <div className="relative">
                  <Building2 className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-white/30" />
                  <input
                    type="text"
                    required
                    value={organizationName}
                    onChange={(e) => setOrganizationName(e.target.value)}
                    placeholder="Apex Consumer Brands"
                    className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] pl-9 pr-4 py-2.5 text-sm text-white placeholder:text-white/30 focus:border-teal-400 focus:outline-none focus:ring-1 focus:ring-teal-400/40 transition-all"
                  />
                </div>
              </div>
              )}

              {error && (
                <div className="flex items-center gap-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={handleBack}
                  disabled={submitting}
                  className="flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.12] px-4 py-3 text-sm font-medium text-white/70 hover:bg-white/[0.06] hover:text-white disabled:opacity-50 transition-all cursor-pointer"
                >
                  <ArrowLeft className="h-4 w-4" />
                  <span>Back</span>
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="flex-1 flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-teal-400 to-indigo-500 px-4 py-3 text-sm font-bold text-slate-950 hover:opacity-90 disabled:opacity-50 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
                >
                  <span>{submitting ? "Initializing..." : inviteToken ? "Join team" : "Create Organization"}</span>
                  <ArrowRight className="h-4 w-4" />
                </button>
              </div>
              <p className="text-[11px] text-white/30">
                Back signs you out of this account so you can register with a different email.
              </p>
            </form>
          )}
        </GlassCard>

        <p className="text-center text-xs text-white/40">
          Already have an account?{" "}
          <Link href="/login" className="text-teal-400 hover:underline font-medium">
            Sign In
          </Link>
        </p>
      </div>
    </div>
  );
}
