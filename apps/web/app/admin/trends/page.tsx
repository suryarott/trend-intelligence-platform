"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { keepSeparateReviewItem, mergeReviewItem, ReviewQueueItem, getReviewQueue } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, buttonSecondary, card } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);
const REASON_LABEL: Record<string, string> = {
  below_auto_merge_threshold: "below auto-merge threshold",
  category_mismatch: "category mismatch",
  awaiting_classification: "awaiting classification",
};

/** §27.20 Admin Trend Management — the dedup_trends review queue,
 * [Merge]/[Keep Separate]/[View Evidence]. */
export default function AdminTrendsPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [items, setItems] = useState<ReviewQueueItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  async function refresh(token: string) {
    setItems(await getReviewQueue(token));
  }

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load review queue"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleMerge(id: string) {
    if (!session) return;
    setPendingId(id);
    setError(null);
    try {
      await mergeReviewItem(session.accessToken, id);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to merge");
    } finally {
      setPendingId(null);
    }
  }

  async function handleKeepSeparate(id: string) {
    if (!session) return;
    setPendingId(id);
    setError(null);
    try {
      await keepSeparateReviewItem(session.accessToken, id);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update");
    } finally {
      setPendingId(null);
    }
  }

  if (!session) return null;

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-4xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Trend Management — Review Queue ({items.length})</h1>

        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

        <div className="mt-6 space-y-3">
          {loading ? (
            <p className="text-sm text-neutral-500">Loading...</p>
          ) : items.length === 0 ? (
            <p className="text-sm text-neutral-500">No items in review queue.</p>
          ) : (
            items.map((item) => (
              <div key={item.id} className={card}>
                <p className="text-sm">
                  <span className="font-medium">{item.trend_name}</span> / <span className="font-medium">{item.candidate_trend_name}</span>{" "}
                  <span className="text-neutral-500">
                    similarity {item.similarity.toFixed(2)} — {REASON_LABEL[item.reason] ?? item.reason}
                  </span>
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <button className={button} disabled={pendingId === item.id} onClick={() => handleMerge(item.id)}>
                    Merge
                  </button>
                  <button
                    className={buttonSecondary}
                    disabled={pendingId === item.id}
                    onClick={() => handleKeepSeparate(item.id)}
                  >
                    Keep Separate
                  </button>
                  <button
                    className={buttonSecondary}
                    onClick={() => setExpanded(expanded === item.id ? null : item.id)}
                  >
                    View Evidence
                  </button>
                </div>
                {expanded === item.id && (
                  <div className="mt-3 grid grid-cols-2 gap-4 border-t border-neutral-100 pt-3 text-xs text-neutral-500">
                    <div>
                      <p className="font-medium text-neutral-700">{item.trend_name}</p>
                      <p>id: {item.trend_id}</p>
                    </div>
                    <div>
                      <p className="font-medium text-neutral-700">{item.candidate_trend_name}</p>
                      <p>id: {item.candidate_trend_id}</p>
                    </div>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </main>
  );
}
