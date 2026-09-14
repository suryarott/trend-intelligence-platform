"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { getIngestionOverview, IngestionOverview } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { card } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);
const STATUS_COLOR: Record<string, string> = {
  UP: "bg-green-100 text-green-800",
  DOWN: "bg-red-100 text-red-800",
  DISABLED: "bg-neutral-100 text-neutral-500",
  STUB: "bg-amber-100 text-amber-800",
};
const SOURCE_LABEL: Record<string, string> = {
  google_trends: "Google Trends",
  reddit: "Reddit",
  web_scraping: "Web scraping",
  youtube: "YouTube",
  keyword_planner: "Keyword Planner",
  ebay: "eBay",
  etsy: "Etsy",
  dataforseo_keywords: "Keyword Data (DataForSEO)",
};

/** What the separate ingestion-engine service has produced, as seen from
 * this app's own side of the boundary — this app never calls that
 * service directly (apps/ingestion-engine/README.md), so everything here
 * comes from staged_raw_signals/staged_products (migration 0017) and
 * what app/tasks/staged_ingestion.py did with them. */
export default function AdminIngestionPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [data, setData] = useState<IngestionOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    getIngestionOverview(s.accessToken)
      .then(setData)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load ingestion overview"))
      .finally(() => setLoading(false));
  }, [router]);

  if (!session) return null;

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-5xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Ingestion Engine</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Produced by the separate ingestion-engine service — see its own README for what it does and how it's
          gated. This app has no live connection to it; everything below is what's shown up staged so far.
        </p>

        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

        {loading ? (
          <p className="mt-6 text-sm text-neutral-500">Loading...</p>
        ) : (
          data && (
            <>
              <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
                {data.sources.map((s) => (
                  <div key={s.name} className={card}>
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{SOURCE_LABEL[s.name] ?? s.name}</span>
                      <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_COLOR[s.status] ?? "bg-neutral-100"}`}>
                        {s.status}
                      </span>
                    </div>
                    <p className="mt-2 text-xs text-neutral-500">{s.enabled ? "Enabled" : "Disabled"}</p>
                    <p className="mt-1 text-xs text-neutral-500">
                      Staged, not yet picked up: <span className="font-medium text-neutral-700">{s.staged_pending}</span>
                    </p>
                    <p className="mt-1 text-xs text-neutral-500">
                      Ingested last 24h: <span className="font-medium text-neutral-700">{s.signals_ingested_24h}</span>
                    </p>
                    <p className="mt-1 text-xs text-neutral-400">
                      Last success: {s.last_success_at ? new Date(s.last_success_at).toLocaleString() : "never"}
                    </p>
                  </div>
                ))}
              </div>

              <h2 className="mt-10 text-sm font-medium text-neutral-700">Recently staged signals</h2>
              {data.recent_staged_signals.length === 0 ? (
                <p className="mt-3 text-sm text-neutral-500">
                  Nothing staged yet — the engine hasn't produced anything, or every source is disabled.
                </p>
              ) : (
                <div className={`${card} mt-3 divide-y divide-neutral-100 p-0`}>
                  {data.recent_staged_signals.map((row) => (
                    <div key={row.id} className="flex items-start justify-between gap-4 px-4 py-3">
                      <div>
                        <p className="text-sm">{row.raw_text}</p>
                        <p className="mt-1 text-xs text-neutral-400">
                          {SOURCE_LABEL[row.source] ?? row.source} · {new Date(row.scraped_at).toLocaleString()}
                          {row.engagement !== null && ` · engagement ${row.engagement}`}
                        </p>
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${
                          row.processed_at ? "bg-green-100 text-green-800" : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        {row.processed_at ? "picked up" : "pending"}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              <h2 className="mt-10 text-sm font-medium text-neutral-700">Recently staged products</h2>
              {data.recent_staged_products.length === 0 ? (
                <p className="mt-3 text-sm text-neutral-500">No structured product data staged yet.</p>
              ) : (
                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
                  {data.recent_staged_products.map((p) => (
                    <a
                      key={p.id}
                      href={p.product_url ?? undefined}
                      target="_blank"
                      rel="noreferrer"
                      className={`${card} block hover:border-neutral-400`}
                    >
                      {p.image_url && (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={p.image_url} alt={p.name} className="mb-2 h-24 w-full object-contain" />
                      )}
                      <p className="text-sm font-medium">{p.name}</p>
                      <p className="mt-1 text-xs text-neutral-500">
                        {p.category ?? "Uncategorized"}
                        {p.price !== null && ` · ${p.currency ?? ""}${p.price}`}
                      </p>
                    </a>
                  ))}
                </div>
              )}
            </>
          )
        )}
      </div>
    </main>
  );
}
