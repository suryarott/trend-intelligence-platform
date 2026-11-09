"use client";

import React from "react";
import Link from "next/link";
import { SignIn } from "@clerk/nextjs";
import { useClerkBridge, WrongAccount, Audience } from "@/lib/useClerkBridge";
import { GlassCard } from "@/components/GlassCard";
import { AlertCircle, ShieldCheck } from "lucide-react";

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

const WRONG_ACCOUNT_TEXT: Record<WrongAccount["reason"], string> = {
  is_admin: "is a platform admin account. This is the client sign-in.",
  is_client: "is a client account, not a platform admin.",
  no_admin: "is not a platform admin.",
};

/**
 * The one sign-in page behind both /login (clients) and /admin/login
 * (platform admins). Each accepts only its own kind of account, so the two
 * flows stay separate (see lib/useClerkBridge.ts).
 */
export function SignInPage({ audience }: { audience: Audience }) {
  const { isLoaded, isSignedIn, bridging, error, wrongAccount, switchAccount } = useClerkBridge(audience);
  const isAdmin = audience === "admin";
  const selfPath = isAdmin ? "/admin/login" : "/login";
  const otherPage = isAdmin ? { href: "/login", label: "Go to client sign-in" } : { href: "/admin/login", label: "Go to admin sign-in" };

  return (
    <div className="min-h-screen animated-gradient-bg flex items-center justify-center p-4 relative overflow-hidden">
      {/* Dynamic Background Glows */}
      <div className="absolute top-1/4 left-1/3 -translate-x-1/2 -translate-y-1/2 w-96 h-96 bg-teal-500/10 rounded-full blur-3xl pointer-events-none" />
      <div className="absolute bottom-1/4 right-1/3 translate-x-1/2 translate-y-1/2 w-96 h-96 bg-indigo-500/10 rounded-full blur-3xl pointer-events-none" />

      <div className="w-full max-w-md space-y-6 relative z-10 animate-fade-in">
        {/* Brand Header */}
        <div className="text-center space-y-2">
          <div className="inline-flex items-center justify-center h-12 w-12 rounded-2xl bg-gradient-to-tr from-teal-400 to-indigo-600 p-[1px] shadow-xl shadow-teal-500/20 mb-2">
            <div className="h-full w-full rounded-2xl bg-surface-base flex items-center justify-center">
              {isAdmin ? (
                <ShieldCheck className="h-5 w-5 text-indigo-300" />
              ) : (
                <span className="font-mono font-black text-transparent bg-clip-text bg-gradient-to-r from-teal-400 to-indigo-400 text-xl">
                  N
                </span>
              )}
            </div>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">{isAdmin ? "Platform Admin" : "Sign In to Nexsys"}</h1>
          <p className="text-xs text-white/50">
            {isAdmin ? "Sign in to the Nexsys platform admin console" : "Autonomous Trend Intelligence & Market Signal Detection"}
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

          {!isLoaded ? null : wrongAccount ? (
            <div className="space-y-4 text-center">
              <p className="text-sm text-white/80">
                <span className="font-mono text-teal-300">{wrongAccount.email}</span> {WRONG_ACCOUNT_TEXT[wrongAccount.reason]}
              </p>
              <button
                onClick={switchAccount}
                className="w-full rounded-xl bg-gradient-to-r from-indigo-500 to-teal-400 px-4 py-2.5 text-sm font-bold text-slate-950 hover:opacity-90 transition-all cursor-pointer"
              >
                Sign out and use a different account
              </button>
              {wrongAccount.reason !== "no_admin" && (
                <Link href={otherPage.href} className="block text-xs text-teal-400 hover:underline font-medium">
                  {otherPage.label}
                </Link>
              )}
            </div>
          ) : bridging || isSignedIn ? (
            // Clerk's <SignIn/> refuses to render while a session already
            // exists and navigates away from inside its own effect, which
            // used to win the race against the bridge effect (found
            // 2026-09-26: no real account ever reached the backend). So
            // <SignIn/> is never mounted once isSignedIn is true; the
            // bridge effect is then the only thing driving the sign-in.
            <p className="text-center text-sm text-white/60 py-8">Signing you in…</p>
          ) : (
            // Stay on this page after Clerk signs the person in. Clerk's
            // default is "/", which bounced an admin through the client
            // dashboard to /login, where the client bridge found no
            // workspace and sent them to /signup (reported 2026-10-12).
            <SignIn
              routing="hash"
              forceRedirectUrl={selfPath}
              signUpForceRedirectUrl={selfPath}
              signUpUrl={isAdmin ? undefined : "/signup"}
              appearance={isAdmin ? { elements: { ...clerkAppearance.elements, footerAction: { display: "none" } } } : clerkAppearance}
            />
          )}
        </GlassCard>

        {/* Footer */}
        {isAdmin ? (
          <p className="text-center text-xs text-white/40">
            Not an admin?{" "}
            <Link href="/login" className="text-teal-400 hover:underline font-medium">
              Client sign-in
            </Link>
          </p>
        ) : (
          <>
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
          </>
        )}
      </div>
    </div>
  );
}
