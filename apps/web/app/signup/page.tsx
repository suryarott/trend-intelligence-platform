"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { devLogin, signup } from "@/lib/api";
import { setSession } from "@/lib/session";
import { button, card, errorText, input, label } from "@/lib/styles";

/** §9 Client Onboarding step 1 — creates the organization + a bare
 * business_profile row (apps/api's /auth/signup does both in one
 * transaction). Org details and the profile itself are filled in on the
 * next two screens. */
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
      });
      router.push("/onboarding/org");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto max-w-sm px-6 py-16">
      <h1 className="text-2xl font-semibold">Create your organization</h1>
      <p className="mt-1 text-sm text-neutral-500">
        Local dev sign-up — see apps/api/README.md for the real Clerk flow once it's wired.
      </p>
      <form onSubmit={handleSubmit} className={`${card} mt-6 space-y-4`}>
        <div>
          <label className={label} htmlFor="email">
            Email
          </label>
          <input
            id="email"
            type="email"
            required
            className={input}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </div>
        <div>
          <label className={label} htmlFor="organization_name">
            Organization name
          </label>
          <input
            id="organization_name"
            type="text"
            required
            className={input}
            value={organizationName}
            onChange={(e) => setOrganizationName(e.target.value)}
            placeholder="Acme Outdoor Co."
          />
        </div>
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={submitting} className={`${button} w-full`}>
          {submitting ? "Creating..." : "Create organization"}
        </button>
      </form>
      <p className="mt-4 text-sm text-neutral-500">
        Already have an account? <Link href="/login" className="underline">Log in</Link>
      </p>
    </main>
  );
}
