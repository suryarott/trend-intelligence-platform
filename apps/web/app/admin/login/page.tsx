"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { devAdminSignup, devLogin, login } from "@/lib/api";
import { setSession } from "@/lib/session";
import { GlassCard } from "@/components/GlassCard";
import { ArrowRight, ShieldCheck, AlertCircle } from "lucide-react";

/**
 * Local-only platform-admin bootstrap (apps/api/app/routers/auth.py's
 * /auth/dev-admin-signup) — separate from the client /login flow since the
 * backend genuinely distinguishes the two: admins live under a reserved
 * pseudo-org, not a real client organization. A second visit with the same
 * email logs in instead of re-creating (mirrors /auth/login's idempotent
 * identity behavior).
 */
export default function AdminLoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const { identity_token } = await devLogin(email);
      let session;
      try {
        session = await devAdminSignup(identity_token, "platform_admin");
      } catch {
        session = await login(identity_token);
      }
      setSession({
        accessToken: session.access_token,
        organizationId: session.organization_id,
        role: session.role,
        userEmail: email,
      });
      router.push("/admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to sign in as admin.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen animated-gradient-bg flex items-center justify-center p-4 relative overflow-hidden">
      <div className="absolute top-1/4 left-1/3 -translate-x-1/2 -translate-y-1/2 w-96 h-96 bg-indigo-500/10 rounded-full blur-3xl pointer-events-none" />
      <div className="absolute bottom-1/4 right-1/3 translate-x-1/2 translate-y-1/2 w-96 h-96 bg-teal-500/10 rounded-full blur-3xl pointer-events-none" />

      <div className="w-full max-w-md space-y-6 relative z-10 animate-fade-in">
        <div className="text-center space-y-2">
          <div className="inline-flex items-center justify-center h-12 w-12 rounded-2xl bg-gradient-to-tr from-indigo-500 to-teal-400 p-[1px] shadow-xl shadow-indigo-500/20 mb-2">
            <div className="h-full w-full rounded-2xl bg-[#06080f] flex items-center justify-center">
              <ShieldCheck className="h-5 w-5 text-indigo-300" />
            </div>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Platform Admin</h1>
          <p className="text-xs text-white/50">Local dev sign-in for the Nexsys platform admin console</p>
          <p className="text-xs text-white/50">
            On the live site, admins sign in at{" "}
            <Link href="/login" className="text-teal-400 hover:underline font-medium">
              /login
            </Link>
            .
          </p>
        </div>

        <GlassCard variant="active" className="p-8 border-white/[0.12] space-y-6">
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-mono uppercase tracking-wider text-white/60 mb-2">Admin Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="admin@nexsys.ai"
                className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-4 py-2.5 text-sm text-white placeholder:text-white/30 focus:border-indigo-400 focus:outline-none focus:ring-1 focus:ring-indigo-400/40 transition-all font-mono"
              />
            </div>

            {error && (
              <div className="flex items-center gap-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-indigo-500 to-teal-400 px-4 py-3 text-sm font-bold text-slate-950 hover:opacity-90 disabled:opacity-50 transition-all shadow-lg shadow-indigo-500/20 cursor-pointer"
            >
              <span>{submitting ? "Authenticating..." : "Enter Admin Console"}</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>
        </GlassCard>

        <p className="text-center text-xs text-white/40">
          Not an admin?{" "}
          <Link href="/login" className="text-teal-400 hover:underline font-medium">
            Client sign-in
          </Link>
        </p>
      </div>
    </div>
  );
}
