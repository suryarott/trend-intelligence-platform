"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { devLogin, login, ApiError } from "@/lib/api";
import { setSession } from "@/lib/session";
import { GlassCard } from "@/components/GlassCard";
import { ArrowRight, UserCheck, AlertCircle } from "lucide-react";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function performLogin(targetEmail: string) {
    setError(null);
    setSubmitting(true);
    try {
      const { identity_token } = await devLogin(targetEmail);
      const session = await login(identity_token);
      setSession({
        accessToken: session.access_token,
        organizationId: session.organization_id,
        role: session.role,
        userEmail: targetEmail,
      });
      router.push("/");
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setError("Account not registered. Please sign up to initialize your workspace.");
      } else {
        setError(err instanceof Error ? err.message : "Failed to sign in.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!email) return;
    performLogin(email);
  };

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
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-mono uppercase tracking-wider text-white/60 mb-2">
                Work Email
              </label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="analyst@nexsys.ai"
                className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-4 py-2.5 text-sm text-white placeholder:text-white/30 focus:border-teal-400 focus:outline-none focus:ring-1 focus:ring-teal-400/40 transition-all font-mono"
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
              className="w-full flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-teal-400 to-indigo-500 px-4 py-3 text-sm font-bold text-slate-950 hover:opacity-90 disabled:opacity-50 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
            >
              <span>{submitting ? "Authenticating..." : "Continue to Platform"}</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>

          {/* Quick Demo Login (local dev only — apps/api/app/routers/auth.py) */}
          <div className="pt-4 border-t border-white/[0.08] space-y-3">
            <p className="text-[11px] font-mono text-white/40 uppercase tracking-wider text-center">
              Quick Test Sign-In
            </p>
            <button
              type="button"
              onClick={() => performLogin("demo@trendline.local")}
              className="w-full flex items-center justify-center gap-1.5 p-2 rounded-xl bg-white/[0.03] border border-white/[0.08] hover:border-indigo-500/40 hover:bg-white/[0.06] text-xs text-white/70 hover:text-white transition-all"
            >
              <UserCheck className="h-3.5 w-3.5 text-indigo-400" />
              <span>Demo Client User</span>
            </button>
          </div>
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
