"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { listTrends, Trend } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { input, label, lifecycleBadgeClass } from "@/lib/styles";

const LIFECYCLE_STAGES = ["EMERGING", "ACCELERATING", "PEAK", "DECLINING", "DORMANT"];

/** §27.8 All Trends Explorer — every platform-wide trend (not just this
 * org's relevant ones — see /trends/relevant for that), with the
 * Type/Category/Lifecycle/Search filters and the "Relevant?" column the
 * wireframe specifies. */
export default function TrendsExplorerPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [trends, setTrends] = useState<Trend[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [trendType, setTrendType] = useState("");
  const [category, setCategory] = useState("");
  const [lifecycleStage, setLifecycleStage] = useState("");
  const [search, setSearch] = useState("");

  async function refresh(token: string) {
    const rows = await listTrends(token, {
      trend_type: trendType || undefined,
      category: category || undefined,
      lifecycle_stage: lifecycleStage || undefined,
      search: search || undefined,
    });
    setTrends(rows);
  }

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load trends"))
      .finally(() => setLoading(false));
    // Filters re-fetch on their own effect below — this one is mount-only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router]);

  async function applyFilters(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load trends");
    } finally {
      setLoading(false);
    }
  }

  if (!session) return null;

  return (
    <main className="mx-auto max-w-5xl px-6 py-16">
      <h1 className="text-2xl font-semibold">All Trends</h1>
      <p className="mt-1 text-sm text-neutral-500">Every detected trend across the platform.</p>

      <form onSubmit={applyFilters} className="mt-6 flex flex-wrap items-end gap-3">
        <div>
          <label className={label} htmlFor="trend_type">
            Type
          </label>
          <input
            id="trend_type"
            className={input}
            placeholder="e.g. product"
            value={trendType}
            onChange={(e) => setTrendType(e.target.value)}
          />
        </div>
        <div>
          <label className={label} htmlFor="category">
            Category
          </label>
          <input
            id="category"
            className={input}
            placeholder="e.g. fitness_wellness"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          />
        </div>
        <div>
          <label className={label} htmlFor="lifecycle">
            Lifecycle
          </label>
          <select id="lifecycle" className={input} value={lifecycleStage} onChange={(e) => setLifecycleStage(e.target.value)}>
            <option value="">Any</option>
            {LIFECYCLE_STAGES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
        <div className="flex-1">
          <label className={label} htmlFor="search">
            Search
          </label>
          <input
            id="search"
            className={input}
            placeholder="Trend name"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <button type="submit" className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700">
          Filter
        </button>
      </form>

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      <div className="mt-6 overflow-x-auto rounded-lg border border-neutral-200 bg-white">
        <table className="w-full min-w-[640px] text-left text-sm">
          <thead className="border-b border-neutral-200 bg-neutral-50 text-neutral-500">
            <tr>
              <th className="px-4 py-2 font-medium">Trend</th>
              <th className="px-4 py-2 font-medium">Type</th>
              <th className="px-4 py-2 font-medium">Lifecycle</th>
              <th className="px-4 py-2 font-medium">Strength</th>
              <th className="px-4 py-2 font-medium">Relevant?</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-neutral-400">
                  Loading...
                </td>
              </tr>
            ) : trends.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-neutral-500">
                  No trends match your filters.
                </td>
              </tr>
            ) : (
              trends.map((t) => (
                <tr key={t.id} className="border-b border-neutral-100 last:border-0">
                  <td className="px-4 py-2">
                    <Link href={`/trends/${t.id}`} className="font-medium hover:underline">
                      {t.name}
                    </Link>
                  </td>
                  <td className="px-4 py-2 text-neutral-600">{t.trend_type?.join(", ") ?? "—"}</td>
                  <td className="px-4 py-2">
                    {t.lifecycle_stage ? (
                      <span className={lifecycleBadgeClass(t.lifecycle_stage)}>{t.lifecycle_stage}</span>
                    ) : (
                      <span className="text-neutral-400">—</span>
                    )}
                  </td>
                  <td className="px-4 py-2 text-neutral-600">
                    {t.trend_strength !== null ? Math.round(t.trend_strength) : "—"}
                  </td>
                  <td className="px-4 py-2">{t.relevant ? "Yes" : "No"}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </main>
  );
}
