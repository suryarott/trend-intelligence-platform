"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { getMyOrganization, updateMyOrganization } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, card, errorText, input, label } from "@/lib/styles";

const PRICE_POSITIONS = ["budget", "mid", "premium", "luxury"];

export default function OrgSetupPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [industry, setIndustry] = useState("");
  const [primaryMarket, setPrimaryMarket] = useState("");
  const [pricePosition, setPricePosition] = useState("");

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    getMyOrganization(s.accessToken)
      .then((org) => {
        setIndustry(org.industry ?? "");
        setPrimaryMarket(org.primary_market ?? "");
        setPricePosition(org.price_position ?? "");
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load organization"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setError(null);
    setSaving(true);
    try {
      await updateMyOrganization(session.accessToken, {
        industry: industry || undefined,
        primary_market: primaryMarket || undefined,
        price_position: pricePosition || undefined,
      });
      router.push("/onboarding/profile");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save organization");
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return <main className="mx-auto max-w-lg px-6 py-16 text-sm text-neutral-500">Loading...</main>;
  }

  return (
    <main className="mx-auto max-w-lg px-6 py-16">
      <h1 className="text-2xl font-semibold">Organization setup</h1>
      <p className="mt-1 text-sm text-neutral-500">
        Step 2 of onboarding (§9) — this feeds trend relevance scoring alongside the business profile.
      </p>
      <form onSubmit={handleSubmit} className={`${card} mt-6 space-y-4`}>
        <div>
          <label className={label} htmlFor="industry">
            Industry
          </label>
          <input
            id="industry"
            type="text"
            className={input}
            value={industry}
            onChange={(e) => setIndustry(e.target.value)}
            placeholder="outdoor_gear, wellness, beauty, ..."
          />
        </div>
        <div>
          <label className={label} htmlFor="primary_market">
            Primary market
          </label>
          <input
            id="primary_market"
            type="text"
            className={input}
            value={primaryMarket}
            onChange={(e) => setPrimaryMarket(e.target.value)}
            placeholder="US"
          />
        </div>
        <div>
          <label className={label} htmlFor="price_position">
            Price position
          </label>
          <select
            id="price_position"
            className={input}
            value={pricePosition}
            onChange={(e) => setPricePosition(e.target.value)}
          >
            <option value="">Select...</option>
            {PRICE_POSITIONS.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={saving} className={`${button} w-full`}>
          {saving ? "Saving..." : "Continue to business profile"}
        </button>
      </form>
    </main>
  );
}
