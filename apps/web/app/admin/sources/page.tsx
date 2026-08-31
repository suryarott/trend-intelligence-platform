"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { AdminSource, listAdminSources, retryAdminSource, updateAdminSource } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { buttonSecondary, card } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);
const STATUS_COLOR: Record<string, string> = {
  UP: "bg-green-100 text-green-800",
  DOWN: "bg-red-100 text-red-800",
  DISABLED: "bg-neutral-100 text-neutral-500",
  STUB: "bg-amber-100 text-amber-800",
};

/** §27.21 Admin Data Source Management — "Source | Status | Last Success
 * | Error Rate | Actions", [Disable]/[Retry]. */
export default function AdminSourcesPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [sources, setSources] = useState<AdminSource[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);

  async function refresh(token: string) {
    setSources(await listAdminSources(token));
  }

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load sources"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleToggle(source: AdminSource) {
    if (!session) return;
    setPendingId(source.id);
    setError(null);
    try {
      await updateAdminSource(session.accessToken, source.id, !source.enabled);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update source");
    } finally {
      setPendingId(null);
    }
  }

  async function handleRetry(source: AdminSource) {
    if (!session) return;
    setPendingId(source.id);
    setError(null);
    try {
      await retryAdminSource(session.accessToken, source.id);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to retry source");
    } finally {
      setPendingId(null);
    }
  }

  if (!session) return null;

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-4xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Data Source Management</h1>

        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

        <div className="mt-6 space-y-3">
          {loading ? (
            <p className="text-sm text-neutral-500">Loading...</p>
          ) : (
            sources.map((s) => (
              <div key={s.id} className={`${card} flex items-center justify-between`}>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{s.name}</span>
                    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_COLOR[s.status] ?? "bg-neutral-100"}`}>
                      {s.status}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-neutral-500">
                    Last success: {s.last_success_at ? new Date(s.last_success_at).toLocaleString() : "never"}
                    {s.error_rate !== null && ` — error rate: ${(s.error_rate * 100).toFixed(0)}%`}
                  </p>
                  {s.legal_basis && <p className="mt-1 max-w-md text-xs text-neutral-400">{s.legal_basis}</p>}
                </div>
                <div className="flex shrink-0 gap-2">
                  {s.toggleable ? (
                    <button className={buttonSecondary} disabled={pendingId === s.id} onClick={() => handleToggle(s)}>
                      {s.enabled ? "Disable" : "Enable"}
                    </button>
                  ) : (
                    <button className={buttonSecondary} disabled={pendingId === s.id} onClick={() => handleRetry(s)}>
                      Retry
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </main>
  );
}
