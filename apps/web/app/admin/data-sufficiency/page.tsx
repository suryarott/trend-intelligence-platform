"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { AdminDataSufficiencyRow, listDataSufficiency } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { card } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);

/** Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — the new Admin panel
 * Sprint 13's data-sufficiency tracking feeds: per org, how many weeks of
 * sales history exist and whether apps/forecasting-engine's
 * forecast_outcomes job has started logging predicted-vs-actual pairs
 * for it. This is a human-in-the-loop signal, not an automated gate
 * (same BR-010 principle as scoring-rule changes) — a Platform Admin
 * looks at this to decide when a pilot org is ready for Sprint 16's
 * model-training step, nothing here auto-advances anything.
 */
export default function AdminDataSufficiencyPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [rows, setRows] = useState<AdminDataSufficiencyRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    listDataSufficiency(s.accessToken)
      .then(setRows)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load data-sufficiency status"))
      .finally(() => setLoading(false));
  }, [router]);

  if (!session) return null;

  const sufficientCount = rows.filter((r) => r.sufficient).length;

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-4xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Data Sufficiency</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Weeks of sales history per org, and whether forecast-outcome tracking has started —
          {" "}
          {sufficientCount} of {rows.length} org{rows.length === 1 ? "" : "s"} past the 8-week threshold.
        </p>

        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

        <div className="mt-6 overflow-x-auto rounded-lg border border-neutral-200 bg-white">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="border-b border-neutral-200 bg-neutral-50 text-neutral-500">
              <tr>
                <th className="px-4 py-2 font-medium">Organization</th>
                <th className="px-4 py-2 font-medium">Weeks of History</th>
                <th className="px-4 py-2 font-medium">Sufficient</th>
                <th className="px-4 py-2 font-medium">Outcome Tracking</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={4} className="px-4 py-6 text-center text-neutral-400">
                    Loading...
                  </td>
                </tr>
              ) : rows.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-4 py-6 text-center text-neutral-500">
                    No organizations with sales history yet.
                  </td>
                </tr>
              ) : (
                rows
                  .slice()
                  .sort((a, b) => b.weeks_of_history - a.weeks_of_history)
                  .map((row) => (
                    <tr key={row.organization_id} className="border-b border-neutral-100 last:border-0">
                      <td className="px-4 py-2 font-medium">{row.organization_name}</td>
                      <td className="px-4 py-2 text-neutral-600">{row.weeks_of_history.toFixed(1)}</td>
                      <td className="px-4 py-2">
                        <span
                          className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                            row.sufficient ? "bg-green-100 text-green-800" : "bg-neutral-100 text-neutral-500"
                          }`}
                        >
                          {row.sufficient ? "Sufficient" : "Below threshold"}
                        </span>
                      </td>
                      <td className="px-4 py-2 text-neutral-600">{row.forecast_outcomes_active ? "Active" : "Not started"}</td>
                    </tr>
                  ))
              )}
            </tbody>
          </table>
        </div>

        <p className={`${card} mt-6 text-xs text-neutral-500`}>
          8 weeks is docs/FORECASTING_ENGINE_PLAN.md §3.2&apos;s own starting threshold — flagged there (§6) as an
          open item pending a real statistical basis, not a number either side of this pipeline treats as settled.
        </p>
      </div>
    </main>
  );
}
