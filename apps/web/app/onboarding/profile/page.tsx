"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { getBusinessProfile, updateBusinessProfile } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, card, errorText, input, label } from "@/lib/styles";

function toList(value: string): string[] | undefined {
  const items = value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return items.length > 0 ? items : undefined;
}

/** §16 Business Profile — feeds the Client Knowledge Graph. Sprint 0's
 * signup already created an empty row per org; this fills it in. */
export default function BusinessProfilePage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [audienceDescription, setAudienceDescription] = useState("");
  const [geography, setGeography] = useState("");
  const [brandConstraints, setBrandConstraints] = useState("");
  const [competitors, setCompetitors] = useState("");

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    getBusinessProfile(s.accessToken, s.organizationId)
      .then((profile) => {
        setAudienceDescription(profile.audience_description ?? "");
        setGeography((profile.geography ?? []).join(", "));
        setBrandConstraints((profile.brand_constraints ?? []).join(", "));
        setCompetitors((profile.competitors ?? []).join(", "));
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load business profile"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setError(null);
    setSaving(true);
    try {
      await updateBusinessProfile(session.accessToken, session.organizationId, {
        audience_description: audienceDescription || undefined,
        geography: toList(geography),
        brand_constraints: toList(brandConstraints),
        competitors: toList(competitors),
      });
      router.push("/catalog/upload");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save business profile");
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return <main className="mx-auto max-w-lg px-6 py-16 text-sm text-neutral-500">Loading...</main>;
  }

  return (
    <main className="mx-auto max-w-lg px-6 py-16">
      <h1 className="text-2xl font-semibold">Business profile</h1>
      <p className="mt-1 text-sm text-neutral-500">
        Step 3 of onboarding (§16) — audience and brand context that feeds relevance scoring.
      </p>
      <form onSubmit={handleSubmit} className={`${card} mt-6 space-y-4`}>
        <div>
          <label className={label} htmlFor="audience_description">
            Audience description
          </label>
          <textarea
            id="audience_description"
            className={input}
            rows={3}
            value={audienceDescription}
            onChange={(e) => setAudienceDescription(e.target.value)}
            placeholder="Active-lifestyle consumers, 25-40, US"
          />
        </div>
        <div>
          <label className={label} htmlFor="geography">
            Geography <span className="text-neutral-400">(comma-separated)</span>
          </label>
          <input
            id="geography"
            type="text"
            className={input}
            value={geography}
            onChange={(e) => setGeography(e.target.value)}
            placeholder="US, CA"
          />
        </div>
        <div>
          <label className={label} htmlFor="brand_constraints">
            Brand constraints <span className="text-neutral-400">(comma-separated)</span>
          </label>
          <input
            id="brand_constraints"
            type="text"
            className={input}
            value={brandConstraints}
            onChange={(e) => setBrandConstraints(e.target.value)}
            placeholder="no synthetic leather, no single-use plastic"
          />
        </div>
        <div>
          <label className={label} htmlFor="competitors">
            Competitors <span className="text-neutral-400">(comma-separated)</span>
          </label>
          <input
            id="competitors"
            type="text"
            className={input}
            value={competitors}
            onChange={(e) => setCompetitors(e.target.value)}
            placeholder="Yeti, Hydro Flask"
          />
        </div>
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={saving} className={`${button} w-full`}>
          {saving ? "Saving..." : "Continue to catalog upload"}
        </button>
      </form>
    </main>
  );
}
