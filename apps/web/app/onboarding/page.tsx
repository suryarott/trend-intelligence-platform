"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { GlassCard } from "@/components/GlassCard";
import { ArrowRight, CheckCircle2, Sparkles, Building2, DollarSign, Target, AlertCircle } from "lucide-react";
import { getSession } from "@/lib/session";
import { updateMyOrganization } from "@/lib/api";

const INDUSTRIES = [
  "Apparel & Footwear",
  "Consumer Electronics",
  "Home Goods & Furniture",
  "Beauty & Personal Care",
  "Health & Nutritional Supplements",
  "Outdoor & Sporting Equipment",
];

const MARKETS = [
  "North America (US & CA)",
  "European Union & UK",
  "Asia-Pacific (APAC)",
  "Latin America (LATAM)",
  "Global Multi-Region",
];

const PRICE_POSITIONS = [
  { id: "BUDGET", label: "Value / Budget", desc: "High-volume, price-sensitive mass market" },
  { id: "MID_MARKET", label: "Core Mid-Market", desc: "Balanced quality & value for everyday consumers" },
  { id: "PREMIUM", label: "Premium Tier", desc: "Aspirational, design-focused with strong margins" },
  { id: "LUXURY", label: "Luxury / High-End", desc: "Exclusivity, bespoke materials, top-of-market pricing" },
];

export default function OnboardingWizardPage() {
  const router = useRouter();
  const [step, setStep] = useState(1);
  const [industry, setIndustry] = useState(INDUSTRIES[0]);
  const [market, setMarket] = useState(MARKETS[0]);
  const [pricePosition, setPricePosition] = useState("PREMIUM");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!getSession()) router.push("/login");
  }, [router]);

  async function handleComplete() {
    const session = getSession();
    if (!session?.accessToken) {
      router.push("/login");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await updateMyOrganization(session.accessToken, {
        industry,
        primary_market: market,
        price_position: pricePosition,
      });
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save your profile.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#06080f] text-white flex flex-col items-center justify-center p-4">
      <div className="w-full max-w-2xl space-y-8 animate-fade-in">
        {/* Wizard Header */}
        <div className="text-center space-y-3">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-teal-500/10 border border-teal-500/20 text-teal-400 text-xs font-mono">
            <Sparkles className="h-3.5 w-3.5" />
            <span>Tenant Calibration Wizard</span>
          </div>
          <h1 className="text-3xl font-extrabold tracking-tight text-white">
            Fine-Tune Your Intelligence Profile
          </h1>
          <p className="text-sm text-white/50">
            Tell the scoring agents about your brand to tailor opportunity relevance and velocity thresholds.
          </p>

          {/* Stepper Progress */}
          <div className="flex items-center justify-center gap-3 pt-4">
            {[1, 2, 3].map((s) => (
              <div key={s} className="flex items-center gap-2">
                <div
                  className={`h-7 w-7 rounded-full flex items-center justify-center text-xs font-mono font-bold transition-all ${
                    s === step
                      ? "bg-teal-400 text-slate-950 shadow-lg shadow-teal-400/30"
                      : s < step
                      ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                      : "bg-white/[0.05] text-white/40 border border-white/[0.08]"
                  }`}
                >
                  {s < step ? <CheckCircle2 className="h-4 w-4" /> : s}
                </div>
                {s < 3 && (
                  <div
                    className={`w-12 h-0.5 rounded-full transition-colors ${
                      s < step ? "bg-emerald-500/50" : "bg-white/[0.08]"
                    }`}
                  />
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Wizard Step Card */}
        <GlassCard variant="glow" className="p-8 border-white/[0.12]">
          {step === 1 && (
            <div className="space-y-6">
              <div className="flex items-center gap-3 pb-4 border-b border-white/[0.08]">
                <div className="p-2 rounded-xl bg-teal-500/10 text-teal-400 border border-teal-500/20">
                  <Building2 className="h-5 w-5" />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">Select Primary Industry</h3>
                  <p className="text-xs text-white/50">
                    Guides taxonomy clustering and domain-specific signal scrapers
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {INDUSTRIES.map((ind) => (
                  <div
                    key={ind}
                    onClick={() => setIndustry(ind)}
                    className={`p-4 rounded-xl border cursor-pointer transition-all ${
                      industry === ind
                        ? "bg-teal-500/15 border-teal-500/40 text-teal-300 shadow-[0_0_15px_rgba(45,212,191,0.15)]"
                        : "bg-white/[0.02] border-white/[0.06] text-white/70 hover:bg-white/[0.04] hover:text-white"
                    }`}
                  >
                    <span className="text-sm font-medium">{ind}</span>
                  </div>
                ))}
              </div>

              <div className="flex justify-end pt-4 border-t border-white/[0.06]">
                <button
                  type="button"
                  onClick={() => setStep(2)}
                  className="flex items-center gap-2 px-6 py-2.5 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
                >
                  <span>Next: Market Scope</span>
                  <ArrowRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="space-y-6">
              <div className="flex items-center gap-3 pb-4 border-b border-white/[0.08]">
                <div className="p-2 rounded-xl bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
                  <Target className="h-5 w-5" />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">Target Geographic Market</h3>
                  <p className="text-xs text-white/50">
                    Determines localized Google Trends geocodes and regional subreddits
                  </p>
                </div>
              </div>

              <div className="space-y-2.5">
                {MARKETS.map((m) => (
                  <div
                    key={m}
                    onClick={() => setMarket(m)}
                    className={`p-4 rounded-xl border cursor-pointer transition-all flex items-center justify-between ${
                      market === m
                        ? "bg-indigo-500/15 border-indigo-500/40 text-indigo-300 shadow-[0_0_15px_rgba(99,102,241,0.15)]"
                        : "bg-white/[0.02] border-white/[0.06] text-white/70 hover:bg-white/[0.04] hover:text-white"
                    }`}
                  >
                    <span className="text-sm font-medium">{m}</span>
                    {market === m && <CheckCircle2 className="h-4 w-4 text-indigo-400" />}
                  </div>
                ))}
              </div>

              <div className="flex justify-between items-center pt-4 border-t border-white/[0.06]">
                <button
                  type="button"
                  onClick={() => setStep(1)}
                  className="text-xs text-white/50 hover:text-white transition-colors"
                >
                  Back
                </button>
                <button
                  type="button"
                  onClick={() => setStep(3)}
                  className="flex items-center gap-2 px-6 py-2.5 rounded-xl bg-indigo-500 text-white font-bold text-xs hover:bg-indigo-400 transition-all shadow-lg shadow-indigo-500/20 cursor-pointer"
                >
                  <span>Next: Pricing Strategy</span>
                  <ArrowRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="space-y-6">
              <div className="flex items-center gap-3 pb-4 border-b border-white/[0.08]">
                <div className="p-2 rounded-xl bg-amber-500/10 text-amber-400 border border-amber-500/20">
                  <DollarSign className="h-5 w-5" />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">Price Positioning & Margin Goals</h3>
                  <p className="text-xs text-white/50">
                    Used by the opportunity scoring agent to filter margin viability
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {PRICE_POSITIONS.map((pos) => (
                  <div
                    key={pos.id}
                    onClick={() => setPricePosition(pos.id)}
                    className={`p-4 rounded-xl border cursor-pointer transition-all space-y-1 ${
                      pricePosition === pos.id
                        ? "bg-amber-500/15 border-amber-500/40 text-amber-300 shadow-[0_0_15px_rgba(245,158,11,0.15)]"
                        : "bg-white/[0.02] border-white/[0.06] text-white/70 hover:bg-white/[0.04] hover:text-white"
                    }`}
                  >
                    <div className="text-sm font-semibold">{pos.label}</div>
                    <div className="text-xs text-white/50">{pos.desc}</div>
                  </div>
                ))}
              </div>

              {error && (
                <div className="flex items-center gap-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <div className="flex justify-between items-center pt-4 border-t border-white/[0.06]">
                <button
                  type="button"
                  onClick={() => setStep(2)}
                  className="text-xs text-white/50 hover:text-white transition-colors"
                >
                  Back
                </button>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={handleComplete}
                  className="flex items-center gap-2 px-6 py-2.5 rounded-xl bg-gradient-to-r from-teal-400 to-indigo-500 text-slate-950 font-bold text-xs hover:opacity-90 disabled:opacity-50 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
                >
                  <span>{submitting ? "Applying Profile..." : "Complete Setup & Launch"}</span>
                  <Sparkles className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}
        </GlassCard>
      </div>
    </div>
  );
}
