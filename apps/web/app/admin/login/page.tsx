"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { devAdminSignup, devLogin, login } from "@/lib/api";
import { setSession } from "@/lib/session";
import { button, card, errorText, input, label } from "@/lib/styles";

/** Local-only platform-admin bootstrap (app/routers/auth.py's
 * /auth/dev-admin-signup) — mirrors /login's dev-login stand-in, but for
 * the admin app rather than a client org. A second visit with the same
 * email logs in instead of re-creating (mirrors /auth/login's own
 * idempotent-identity behavior). */
export default function AdminLoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const { identity_token } = await devLogin(email);
      let session;
      try {
        session = await devAdminSignup(identity_token, "platform_admin");
      } catch {
        session = await login(identity_token);
      }
      setSession({ accessToken: session.access_token, organizationId: session.organization_id, role: session.role });
      router.push("/admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to sign in as admin");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="mx-auto max-w-sm px-6 py-16">
      <h1 className="text-2xl font-semibold">Admin sign-in</h1>
      <p className="mt-1 text-sm text-neutral-500">
        Local dev sign-in for the platform admin app — see apps/api/app/routers/auth.py.
      </p>
      <form onSubmit={handleSubmit} className={`${card} mt-6 space-y-3`}>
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
          />
        </div>
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={loading} className={button}>
          {loading ? "Signing in..." : "Enter admin app"}
        </button>
      </form>
    </main>
  );
}
