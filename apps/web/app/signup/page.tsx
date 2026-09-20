"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { devLogin, signup, ApiError } from "@/lib/api";
import { setSession } from "@/lib/session";
import { GlassCard } from "@/components/GlassCard";
import { ArrowRight, AlertCircle, Building2, Mail } from "lucide-react";

export default function SignupPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const { identity_token } = await devLogin(email);
      const session = await signup(identity_token, organizationName);
      setSession({
        accessToken: session.access_token,
        organizationId: session.organization_id,
        role: session.role,
        userEmail: email,
      });
      router.push("/onboarding");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError("An account already exists for this email. Please sign in instead.");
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
            <div className="h-full w-full rounded-2xl bg-[#06080f] flex items-center justify-center">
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
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-mono uppercase tracking-wider text-white/60 mb-2">
                Work Email
              </label>
              <div className="relative">
                <Mail className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-white/30" />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="analyst@brand.com"
                  className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] pl-9 pr-4 py-2.5 text-sm text-white placeholder:text-white/30 focus:border-teal-400 focus:outline-none focus:ring-1 focus:ring-teal-400/40 transition-all font-mono"
                />
              </div>
            </div>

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
              <span>{submitting ? "Initializing..." : "Create Organization"}</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>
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
