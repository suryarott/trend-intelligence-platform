"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { GlassCard } from "@/components/GlassCard";
import { ProductImport } from "@/components/ProductImport";
import {
  AlertCircle,
  ArrowRight,
  Building2,
  CheckCircle2,
  DollarSign,
  Package,
  Sparkles,
  Target,
  Users,
} from "lucide-react";
import { MARKET } from "@/lib/market";
import { getSession } from "@/lib/session";
import {
  getBusinessProfile,
  getMyOrganization,
  listProducts,
  updateBusinessProfile,
  updateMyOrganization,
} from "@/lib/api";

// Kept in step with INDUSTRY_IDEAS in apps/api/app/market_ideas.py: each pick
// adds that industry's product ideas to what the client is scored against.
const INDUSTRIES = [
  "Fitness & Gym Equipment",
  "Health & Nutritional Supplements",
  "Outdoor & Sporting Equipment",
  "Apparel & Footwear",
  "Consumer Electronics",
  "Home Goods & Furniture",
  "Beauty & Personal Care",
  "Pet Supplies",
  "Food & Beverage",
  "Toys & Games",
  "Baby & Kids Products",
  "Jewelry & Accessories",
  "Automotive & Motorcycle",
  "Office & Business Supplies",
  "Travel & Luggage",
  "Tools & Home Improvement",
  "Arts, Crafts & Hobbies",
];

// label -> business_profiles.geography codes read by relevance scoring
// (apps/api/app/tasks/relevance.py::_geography_fit_input). Trend data is
// collected for this deployment's market (lib/market.ts), so other markets score lower on geography fit.
const MARKETS: { label: string; geography: string[] }[] = [
  ...(MARKET.code === "IN" ? [{ label: "India", geography: ["IN"] }] : []),
  { label: "North America (US & CA)", geography: ["US", "CA"] },
  { label: "European Union & UK", geography: ["EU", "UK"] },
  { label: "Asia-Pacific (APAC)", geography: ["APAC"] },
  { label: "Latin America (LATAM)", geography: ["LATAM"] },
  { label: "Global Multi-Region", geography: ["GLOBAL"] },
];

// id is what the organization record stores; band is the scoring
// vocabulary (PRICE_BAND_TAXONOMY in apps/api/app/llm.py).
const PRICE_POSITIONS = [
  { id: "BUDGET", band: "budget", label: "Value / Budget", desc: "High-volume, price-sensitive mass market" },
  { id: "MID_MARKET", band: "mid", label: "Core Mid-Market", desc: "Balanced quality & value for everyday consumers" },
  { id: "PREMIUM", band: "premium", label: "Premium Tier", desc: "Aspirational, design-focused with strong margins" },
  { id: "LUXURY", band: "luxury", label: "Luxury / High-End", desc: "Exclusivity, bespoke materials, top-of-market pricing" },
];

const STEPS = ["Industry", "Market", "Pricing", "Customers", "Products"];

function splitList(value: string): string[] | null {
  const items = value
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
  return items.length ? items : null;
}

// Full class strings, not built from a color name: Tailwind only generates
// classes it can find literally in the source.
const SELECTED = {
  teal: "bg-teal-500/15 border-teal-500/40 text-teal-300",
  indigo: "bg-indigo-500/15 border-indigo-500/40 text-indigo-300",
  amber: "bg-amber-500/15 border-amber-500/40 text-amber-300",
};

const optionClass = (selected: boolean, color: keyof typeof SELECTED) =>
  `p-4 rounded-xl border cursor-pointer transition-all ${
    selected ? SELECTED[color] : "bg-white/[0.02] border-white/[0.06] text-white/70 hover:bg-white/[0.04] hover:text-white"
  }`;

const inputClass =
  "w-full rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2.5 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50";

function StepHeader({ icon, title, subtitle }: { icon: React.ReactNode; title: string; subtitle: string }) {
  return (
    <div className="flex items-center gap-3 pb-4 border-b border-white/[0.08]">
      <div className="p-2 rounded-xl bg-teal-500/10 text-teal-400 border border-teal-500/20">{icon}</div>
      <div>
        <h3 className="text-base font-semibold text-white">{title}</h3>
        <p className="text-xs text-white/50">{subtitle}</p>
      </div>
    </div>
  );
}

function Nav({
  onBack,
  onNext,
  nextLabel,
  busy,
}: {
  onBack?: () => void;
  onNext: () => void;
  nextLabel: string;
  busy?: boolean;
}) {
  return (
    <div className="flex justify-between items-center pt-4 border-t border-white/[0.06]">
      {onBack ? (
        <button type="button" onClick={onBack} className="text-xs text-white/50 hover:text-white transition-colors">
          Back
        </button>
      ) : (
        <span />
      )}
      <button
        type="button"
        disabled={busy}
        onClick={onNext}
        className="flex items-center gap-2 px-6 py-2.5 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 disabled:opacity-50 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
      >
        <span>{nextLabel}</span>
        <ArrowRight className="h-4 w-4" />
      </button>
    </div>
  );
}

export default function OnboardingWizardPage() {
  const router = useRouter();
  const [token, setToken] = useState<string | null>(null);
  const [orgId, setOrgId] = useState<string | null>(null);
  const [step, setStep] = useState(1);
  const [industries, setIndustries] = useState<string[]>([]);
  const [otherSelected, setOtherSelected] = useState(false);
  const [otherIndustry, setOtherIndustry] = useState("");
  const [market, setMarket] = useState(MARKETS[0].label);
  const [pricePosition, setPricePosition] = useState("PREMIUM");
  const [audience, setAudience] = useState("");
  const [competitors, setCompetitors] = useState("");
  const [avoid, setAvoid] = useState("");
  const [productCount, setProductCount] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshProductCount = useCallback(async () => {
    if (!token) return;
    try {
      setProductCount((await listProducts(token)).length);
    } catch {
      /* count is informational only */
    }
  }, [token]);

  // Prefill from what's already saved, so "Edit profile" from the
  // dashboard reopens this wizard with the current answers.
  useEffect(() => {
    const session = getSession();
    if (!session) {
      router.push("/login");
      return;
    }
    setToken(session.accessToken);
    setOrgId(session.organizationId);
    (async () => {
      try {
        const org = await getMyOrganization(session.accessToken);
        const savedIndustries = org.industries?.length ? org.industries : org.industry ? [org.industry] : [];
        const saved = savedIndustries.filter((i) => INDUSTRIES.includes(i));
        const savedOther = savedIndustries.find((i) => !INDUSTRIES.includes(i));
        if (saved.length) setIndustries(saved);
        if (savedOther) {
          setOtherSelected(true);
          setOtherIndustry(savedOther);
        }
        if (org.primary_market && MARKETS.some((m) => m.label === org.primary_market)) setMarket(org.primary_market);
        if (org.price_position && PRICE_POSITIONS.some((p) => p.id === org.price_position))
          setPricePosition(org.price_position);
        const profile = await getBusinessProfile(session.accessToken, session.organizationId);
        setAudience(profile.audience_description ?? "");
        setCompetitors((profile.competitors ?? []).join(", "));
        setAvoid((profile.brand_constraints ?? []).join(", "));
      } catch {
        /* first visit: nothing saved yet */
      }
    })();
  }, [router]);

  useEffect(() => {
    refreshProductCount();
  }, [refreshProductCount]);

  async function saveProfile() {
    if (!token || !orgId) return;
    setSaving(true);
    setError(null);
    try {
      const priceBand = PRICE_POSITIONS.find((p) => p.id === pricePosition)?.band ?? null;
      const selectedIndustries = [
        ...industries,
        ...(otherSelected && otherIndustry.trim() ? [otherIndustry.trim()] : []),
      ];
      if (selectedIndustries.length === 0) {
        setError("Choose at least one industry.");
        setSaving(false);
        return;
      }
      if (otherSelected && !otherIndustry.trim()) {
        setError("Enter your industry name, or unselect Other.");
        setSaving(false);
        return;
      }
      await updateMyOrganization(token, { industries: selectedIndustries, primary_market: market, price_position: pricePosition });
      await updateBusinessProfile(token, orgId, {
        audience_description: audience.trim() || null,
        geography: MARKETS.find((m) => m.label === market)?.geography ?? null,
        price_position: priceBand,
        competitors: splitList(competitors),
        brand_constraints: splitList(avoid),
      });
      setStep(5);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save your profile.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="min-h-screen bg-surface-base text-white flex flex-col items-center justify-center p-4">
      <div className={`w-full ${step === 5 ? "max-w-4xl" : "max-w-2xl"} space-y-8 animate-fade-in`}>
        <div className="text-center space-y-3">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-teal-500/10 border border-teal-500/20 text-teal-400 text-xs font-mono">
            <Sparkles className="h-3.5 w-3.5" />
            <span>Set up your workspace</span>
          </div>
          <h1 className="text-3xl font-extrabold tracking-tight text-white">Tell us about your brand</h1>
          <p className="text-sm text-white/50">
            Your answers and products decide which trends are relevant to you and how opportunities are scored.
          </p>

          <div className="flex items-center justify-center gap-2 pt-4 flex-wrap">
            {STEPS.map((label, i) => {
              const s = i + 1;
              return (
                <div key={label} className="flex items-center gap-2">
                  <div
                    className={`h-7 w-7 rounded-full flex items-center justify-center text-xs font-mono font-bold ${
                      s === step
                        ? "bg-teal-400 text-slate-950"
                        : s < step
                        ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                        : "bg-white/[0.05] text-white/40 border border-white/[0.08]"
                    }`}
                  >
                    {s < step ? <CheckCircle2 className="h-4 w-4" /> : s}
                  </div>
                  <span className={`text-[11px] ${s === step ? "text-white" : "text-white/40"}`}>{label}</span>
                  {s < STEPS.length && <div className="w-6 h-0.5 bg-white/[0.08]" />}
                </div>
              );
            })}
          </div>
        </div>

        <GlassCard variant="glow" className="p-8 border-white/[0.12]">
          {step === 1 && (
            <div className="space-y-6">
              <StepHeader
                icon={<Building2 className="h-5 w-5" />}
                title="Your industries"
                subtitle="Pick every space you sell into. We also watch the products that belong in them (a gym equipment seller sees protein and creatine trends), even before you stock them."
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {INDUSTRIES.map((ind) => {
                  const on = industries.includes(ind);
                  return (
                    <div
                      key={ind}
                      role="checkbox"
                      aria-checked={on}
                      tabIndex={0}
                      onClick={() => setIndustries(on ? industries.filter((i) => i !== ind) : [...industries, ind])}
                      onKeyDown={(e) => {
                        if (e.key === " " || e.key === "Enter") {
                          e.preventDefault();
                          setIndustries(on ? industries.filter((i) => i !== ind) : [...industries, ind]);
                        }
                      }}
                      className={`${optionClass(on, "teal")} flex items-center justify-between`}
                    >
                      <span className="text-sm font-medium">{ind}</span>
                      {on && <CheckCircle2 className="h-4 w-4 text-teal-400" />}
                    </div>
                  );
                })}
                <div
                  role="checkbox"
                  aria-checked={otherSelected}
                  tabIndex={0}
                  onClick={() => setOtherSelected((selected) => !selected)}
                  onKeyDown={(e) => {
                    if (e.key === " " || e.key === "Enter") {
                      e.preventDefault();
                      setOtherSelected((selected) => !selected);
                    }
                  }}
                  className={`${optionClass(otherSelected, "teal")} flex items-center justify-between`}
                >
                  <span className="text-sm font-medium">Other</span>
                  {otherSelected && <CheckCircle2 className="h-4 w-4 text-teal-400" />}
                </div>
              </div>
              {otherSelected && (
                <label className="block space-y-2">
                  <span className="text-xs font-medium text-white/70">Your industry</span>
                  <input
                    value={otherIndustry}
                    onChange={(e) => setOtherIndustry(e.target.value)}
                    maxLength={80}
                    placeholder="e.g. Musical instruments"
                    className={inputClass}
                  />
                  <span className="block text-[11px] text-white/40">
                    Your custom industry will be saved. Suggested-product watchlists are currently curated for the industries above.
                  </span>
                </label>
              )}
              <Nav
                onNext={() => setStep(2)}
                busy={industries.length === 0 && (!otherSelected || !otherIndustry.trim())}
                nextLabel="Next: Market"
              />
            </div>
          )}

          {step === 2 && (
            <div className="space-y-6">
              <StepHeader
                icon={<Target className="h-5 w-5" />}
                title="Where you sell"
                subtitle={`Used for geography fit. Trend data covers ${MARKET.country}.`}
              />
              <div className="space-y-2.5">
                {MARKETS.map((m) => (
                  <div
                    key={m.label}
                    onClick={() => setMarket(m.label)}
                    className={`${optionClass(market === m.label, "indigo")} flex items-center justify-between`}
                  >
                    <span className="text-sm font-medium">{m.label}</span>
                    {market === m.label && <CheckCircle2 className="h-4 w-4 text-indigo-400" />}
                  </div>
                ))}
              </div>
              <Nav onBack={() => setStep(1)} onNext={() => setStep(3)} nextLabel="Next: Pricing" />
            </div>
          )}

          {step === 3 && (
            <div className="space-y-6">
              <StepHeader
                icon={<DollarSign className="h-5 w-5" />}
                title="Price positioning"
                subtitle="Trends in your price band score higher"
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {PRICE_POSITIONS.map((pos) => (
                  <div
                    key={pos.id}
                    onClick={() => setPricePosition(pos.id)}
                    className={`${optionClass(pricePosition === pos.id, "amber")} space-y-1`}
                  >
                    <div className="text-sm font-semibold">{pos.label}</div>
                    <div className="text-xs text-white/50">{pos.desc}</div>
                  </div>
                ))}
              </div>
              <Nav onBack={() => setStep(2)} onNext={() => setStep(4)} nextLabel="Next: Customers" />
            </div>
          )}

          {step === 4 && (
            <div className="space-y-5">
              <StepHeader
                icon={<Users className="h-5 w-5" />}
                title="Your customers and competitors"
                subtitle="Audience overlap is one of the biggest relevance inputs"
              />
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-white/70">Who buys from you?</span>
                <textarea
                  className={inputClass}
                  rows={3}
                  placeholder="e.g. Women 25–40 who run 3–4 times a week, value comfort and sustainable materials, shop online"
                  value={audience}
                  onChange={(e) => setAudience(e.target.value)}
                />
              </label>
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-white/70">Main competitors (comma-separated)</span>
                <input
                  className={inputClass}
                  placeholder="e.g. Hoka, On Running, Allbirds"
                  value={competitors}
                  onChange={(e) => setCompetitors(e.target.value)}
                />
              </label>
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-white/70">
                  Topics you never want recommended (optional, comma-separated)
                </span>
                <input
                  className={inputClass}
                  placeholder="e.g. vaping, fast fashion"
                  value={avoid}
                  onChange={(e) => setAvoid(e.target.value)}
                />
              </label>
              {error && (
                <div className="flex items-center gap-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{error}</span>
                </div>
              )}
              <Nav
                onBack={() => setStep(3)}
                onNext={saveProfile}
                busy={saving}
                nextLabel={saving ? "Saving…" : "Save & add products"}
              />
            </div>
          )}

          {step === 5 && token && (
            <div className="space-y-6">
              <StepHeader
                icon={<Package className="h-5 w-5" />}
                title="Add your products"
                subtitle="Opportunities are found by matching trends to these. You can add more any time in Product Catalog."
              />
              <ProductImport token={token} onChange={refreshProductCount} />
              <div className="flex justify-between items-center pt-4 border-t border-white/[0.06]">
                <button
                  type="button"
                  onClick={() => setStep(4)}
                  className="text-xs text-white/50 hover:text-white transition-colors"
                >
                  Back
                </button>
                <div className="flex items-center gap-4">
                  <span className="text-xs text-white/50">
                    {productCount} product{productCount === 1 ? "" : "s"} in your catalog
                  </span>
                  <button
                    type="button"
                    onClick={() => router.push("/")}
                    className="flex items-center gap-2 px-6 py-2.5 rounded-xl bg-gradient-to-r from-teal-400 to-indigo-500 text-slate-950 font-bold text-xs hover:opacity-90"
                  >
                    <span>{productCount > 0 ? "Go to dashboard" : "Skip for now"}</span>
                    <Sparkles className="h-4 w-4" />
                  </button>
                </div>
              </div>
              {productCount === 0 && (
                <p className="text-xs text-amber-200/70">
                  Without products the dashboard stays empty: opportunities are only created for trends that match
                  something you sell.
                </p>
              )}
            </div>
          )}
        </GlassCard>
      </div>
    </div>
  );
}
