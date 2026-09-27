"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Search } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, ExploreResult, exploreOpportunities } from "@/lib/api";
import { ACTION_STYLES, LIFECYCLE_STYLES, formatNumber } from "@/lib/utils";

/** Manual search: "is X worth pursuing for us?" Finds detected trends for
 * any phrase, shows the client's opportunity when there is one, and
 * otherwise the products of theirs it's closest to. */
export function OpportunityExplorer({ token }: { token: string }) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [results, setResults] = useState<ExploreResult[] | null>(null);
  const [searched, setSearched] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function search(e: React.FormEvent) {
    e.preventDefault();
    const term = q.trim();
    if (term.length < 2) return;
    setLoading(true);
    setError(null);
    try {
      setResults(await exploreOpportunities(token, term));
      setSearched(term);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Search failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <GlassCard className="p-5 space-y-4">
      <form onSubmit={search} className="flex flex-col sm:flex-row gap-2">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-white/30" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Explore any idea: matcha, recovery slides, linen pants…"
            className="w-full rounded-xl bg-white/[0.03] border border-white/[0.08] pl-10 pr-3 py-2.5 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50"
          />
        </div>
        <button
          type="submit"
          disabled={loading || q.trim().length < 2}
          className="flex items-center justify-center gap-2 rounded-xl bg-teal-400 px-5 py-2.5 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50"
        >
          {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Search trends
        </button>
      </form>

      {error && <p className="text-xs text-rose-300">{error}</p>}

      {results && results.length === 0 && (
        <p className="text-xs text-white/50">
          No detected trend mentions &ldquo;{searched}&rdquo; yet. We only find what our sources have picked up; try a
          broader word.
        </p>
      )}

      {results && results.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {results.map((r) => {
            const action = r.action ? ACTION_STYLES[r.action] : null;
            const lifecycle = r.lifecycle_stage ? LIFECYCLE_STYLES[r.lifecycle_stage] : null;
            return (
              <div
                key={r.trend_id}
                className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-4 space-y-2.5 hover:bg-white/[0.04] cursor-pointer"
                onClick={() => router.push(r.opportunity_id ? `/opportunities/${r.opportunity_id}` : `/trends/${r.trend_id}`)}
              >
                <div className="flex items-start justify-between gap-2">
                  <h4 className="text-sm font-semibold text-white line-clamp-2">{r.name}</h4>
                  {lifecycle && (
                    <span className={`shrink-0 text-[10px] font-mono px-2 py-0.5 rounded-full border ${lifecycle.bg} ${lifecycle.text} ${lifecycle.border}`}>
                      {r.lifecycle_stage}
                    </span>
                  )}
                </div>
                <p className="text-[11px] text-white/40">
                  {r.signal_count} signals · {r.source_count} source{r.source_count === 1 ? "" : "s"} ·{" "}
                  {formatNumber(r.total_engagement)} engagement
                  {r.category?.length ? ` · ${r.category.join(", ")}` : ""}
                </p>
                {action ? (
                  <p className="text-xs">
                    <span className={`font-mono font-bold px-2 py-0.5 rounded-full border ${action.bg} ${action.text} ${action.border}`}>
                      {r.action}
                    </span>
                    <span className="text-white/60 ml-2">
                      Your opportunity score {r.opportunity !== null ? Math.round(r.opportunity) : "—"}
                      {r.opportunity_status && r.opportunity_status !== "active" ? ` · ${r.opportunity_status}` : ""}
                    </span>
                  </p>
                ) : (
                  <p className="text-xs text-white/50">Not matched to your catalog yet.</p>
                )}
                {r.closest_products.length > 0 && (
                  <div className="text-[11px] text-white/50 space-y-0.5">
                    <p className="text-white/40">Closest of your products:</p>
                    {r.closest_products.map((p) => (
                      <p key={p.product_id}>
                        {p.name}
                        {p.sku ? ` (${p.sku})` : ""} · {Math.round(p.similarity * 100)}% similar
                        {p.mapped ? " · matched" : ""}
                      </p>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </GlassCard>
  );
}
