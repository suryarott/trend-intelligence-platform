"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ApiError, devLogin, login } from "@/lib/api";
import { setSession } from "@/lib/session";
import { button, card, errorText, input, label } from "@/lib/styles";

/**
 * Stands in for Clerk's hosted sign-in (see lib/session.ts) — collects an
 * email, exchanges it for a dev identity token via /auth/dev-login, then
 * resolves the existing account via /auth/login. A 404 here means no
 * account exists yet, which is exactly what /auth/signup is for.
 */
export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const { identity_token } = await devLogin(email);
      const session = await login(identity_token);
      setSession({
        accessToken: session.access_token,
        organizationId: session.organization_id,
        role: session.role,
      });
      router.push("/onboarding/org");
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setError("No account found for that email — use Signup to create one.");
      } else {
        setError(err instanceof Error ? err.message : "Something went wrong.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto max-w-sm px-6 py-16">
      <h1 className="text-2xl font-semibold">Log in</h1>
      <p className="mt-1 text-sm text-neutral-500">
        Local dev sign-in — see apps/api/README.md for the real Clerk flow once it's wired.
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
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={submitting} className={`${button} w-full`}>
          {submitting ? "Logging in..." : "Log in"}
        </button>
      </form>
      <p className="mt-4 text-sm text-neutral-500">
        No account? <Link href="/signup" className="underline">Sign up</Link>
      </p>
    </main>
  );
}
