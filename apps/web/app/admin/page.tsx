"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { AdminOverview, getAdminOverview } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { card, skeleton } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);

/** §27.18 Admin Dashboard — "Active clients | Trends tracked | Jobs
 * failing! | Avg score latency | Chart: signal volume last 7d". */
export default function AdminDashboardPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    getAdminOverview(s.accessToken)
      .then(setOverview)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load admin overview"))
      .finally(() => setLoading(false));
  }, [router]);

  if (!session) return null;

  const maxCount = Math.max(1, ...(overview?.signal_volume_last_7d.map((d) => d.count) ?? [0]));

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-5xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Platform Overview</h1>
        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}
        {loading ? (
          <div className="mt-6 grid grid-cols-2 gap-4 sm:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className={`${skeleton} h-20`} />
            ))}
          </div>
        ) : overview ? (
          <>
            <div className="mt-6 grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div className={card}>
                <p className="text-xs text-neutral-500">Active clients</p>
                <p className="mt-1 text-2xl font-semibold">{overview.active_clients}</p>
              </div>
              <div className={card}>
                <p className="text-xs text-neutral-500">Trends tracked</p>
                <p className="mt-1 text-2xl font-semibold">{overview.trends_tracked}</p>
              </div>
              <div className={card}>
                <p className="text-xs text-neutral-500">Jobs failing</p>
                <p className={`mt-1 text-2xl font-semibold ${overview.jobs_failing > 0 ? "text-red-600" : ""}`}>
                  {overview.jobs_failing > 0 ? `${overview.jobs_failing} !` : "0"}
                </p>
              </div>
              <div className={card}>
                <p className="text-xs text-neutral-500">Avg score latency</p>
                <p className="mt-1 text-2xl font-semibold">
                  {overview.avg_score_latency_seconds !== null ? `${overview.avg_score_latency_seconds.toFixed(2)}s` : "—"}
                </p>
              </div>
            </div>

            <div className={`${card} mt-6`}>
              <p className="text-sm font-medium text-neutral-700">Signal volume, last 7 days</p>
              <div className="mt-3 space-y-1.5">
                {overview.signal_volume_last_7d.length === 0 ? (
                  <p className="text-sm text-neutral-500">No signal activity in this window.</p>
                ) : (
                  overview.signal_volume_last_7d.map((d) => (
                    <div key={d.day} className="flex items-center gap-3 text-sm">
                      <span className="w-24 shrink-0 text-neutral-600">{d.day}</span>
                      <div className="h-3 flex-1 rounded bg-neutral-100">
                        <div className="h-3 rounded bg-neutral-700" style={{ width: `${(d.count / maxCount) * 100}%` }} />
                      </div>
                      <span className="w-8 shrink-0 text-right text-neutral-500">{d.count}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </>
        ) : null}
      </div>
    </main>
  );
}
