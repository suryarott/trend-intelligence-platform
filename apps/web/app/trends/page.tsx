"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { DataTable, Column } from "@/components/DataTable";
import { StatusBadge } from "@/components/StatusBadge";
import { GlassCard } from "@/components/GlassCard";
import { Compass, Sparkles, ChevronRight } from "lucide-react";
import { LIFECYCLE_STYLES, formatNumber } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";
import { listTrends, Trend, ApiError } from "@/lib/api";

const LIFECYCLE_OPTIONS = ["ALL", "EMERGING", "ACCELERATING", "PEAK", "DECLINING", "DORMANT"];

export default function TrendsExplorerPage() {
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [trends, setTrends] = useState<Trend[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedStage, setSelectedStage] = useState<string>("ALL");
  const [selectedCategory, setSelectedCategory] = useState<string>("ALL");

  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    listTrends(session.accessToken, {
      lifecycle_stage: selectedStage !== "ALL" ? selectedStage : undefined,
      category: selectedCategory !== "ALL" ? selectedCategory : undefined,
    })
      .then((data) => {
        if (!cancelled) setTrends(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load trends.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session, selectedStage, selectedCategory]);

  // Category options are derived from whatever the API has returned so far —
  // there's no separate categories endpoint, so this list only grows as data loads.
  const categoryOptions = useMemo(() => {
    const set = new Set<string>();
    trends.forEach((t) => t.category?.forEach((c) => set.add(c)));
    return ["ALL", ...Array.from(set).sort()];
  }, [trends]);

  const columns: Column<Trend>[] = [
    {
      key: "name",
      header: "Trend Cluster",
      sortable: true,
      render: (row) => (
        <div>
          <span className="font-semibold text-white group-hover:text-teal-300 transition-colors">
            {row.name}
          </span>
          {row.trend_type && row.trend_type.length > 0 && (
            <div className="flex flex-wrap gap-1 mt-1">
              {row.trend_type.map((t) => (
                <span
                  key={t}
                  className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.04] text-white/50"
                >
                  {t}
                </span>
              ))}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "category",
      header: "Category",
      render: (row) => (
        <span className="text-xs text-white/70">
          {row.category && row.category.length > 0 ? row.category.join(", ") : "—"}
        </span>
      ),
    },
    {
      key: "lifecycle_stage",
      header: "Lifecycle Stage",
      sortable: true,
      render: (row) => {
        const stage = row.lifecycle_stage;
        if (!stage) return <span className="text-xs text-white/40">—</span>;
        const style = LIFECYCLE_STYLES[stage] || LIFECYCLE_STYLES.DORMANT;
        return (
          <span
            className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-mono font-medium border ${style.bg} ${style.text} ${style.border}`}
          >
            {stage}
          </span>
        );
      },
    },
    {
      key: "signal_count",
      header: "Captured Signals",
      sortable: true,
      render: (row) => (
        <div className="font-mono text-xs text-white/80">
          <span>{formatNumber(row.signal_count)}</span>
          <span className="text-white/40 ml-1">pts</span>
        </div>
      ),
    },
    {
      key: "classification_confidence",
      header: "Fidelity",
      sortable: true,
      render: (row) =>
        row.classification_confidence === null ? (
          <span className="text-xs text-white/40">—</span>
        ) : (
          <div className="flex items-center gap-2">
            <div className="w-12 h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
              <div
                className="h-full bg-emerald-400 rounded-full"
                style={{ width: `${Math.min(100, Math.max(0, row.classification_confidence * 100))}%` }}
              />
            </div>
            <span className="font-mono text-xs text-emerald-400">
              {Math.round(row.classification_confidence * 100)}%
            </span>
          </div>
        ),
    },
    {
      key: "relevant",
      header: "Relevant",
      render: (row) =>
        row.relevant ? (
          <StatusBadge label="Relevant" variant="emerald" size="sm" />
        ) : (
          <StatusBadge label="Not relevant" variant="neutral" size="sm" />
        ),
    },
    {
      key: "trend_strength",
      header: "Trend Strength",
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs font-bold text-white/80">
          {row.trend_strength === null ? "—" : `${formatNumber(row.trend_strength)}/100`}
        </span>
      ),
    },
    {
      key: "actions",
      header: "",
      className: "text-right",
      render: (row) => (
        <button
          onClick={(e) => {
            e.stopPropagation();
            router.push(`/trends/${row.id}`);
          }}
          className="p-1.5 rounded-lg bg-white/[0.04] hover:bg-teal-500/20 text-white/60 hover:text-teal-300 transition-all"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
      ),
    },
  ];

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Compass className="h-3.5 w-3.5" />
              <span>MARKET DISCOVERY MATRIX</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Trends Explorer
            </h1>
            <p className="text-xs text-white/50">
              Clustered market signals grouped by semantic embedding and velocity metrics.
            </p>
          </div>

          <div className="flex items-center gap-2.5">
            <Link
              href="/trends/relevant"
              className="flex items-center gap-2 px-3.5 py-2 rounded-xl bg-teal-500/10 border border-teal-500/30 text-teal-400 text-xs font-medium hover:bg-teal-500/20 transition-all"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>Relevant Trends View</span>
            </Link>
          </div>
        </div>

        {/* Filter Pills */}
        <div className="flex flex-wrap items-center gap-2 pt-2">
          <span className="text-xs text-white/40 font-mono mr-1">Lifecycle:</span>
          {LIFECYCLE_OPTIONS.map((stage) => (
            <button
              key={stage}
              onClick={() => setSelectedStage(stage)}
              className={`px-3 py-1 rounded-full text-xs font-mono transition-all ${
                selectedStage === stage
                  ? "bg-teal-500/20 text-teal-300 border border-teal-500/40 shadow-sm"
                  : "bg-white/[0.04] text-white/50 border border-white/[0.06] hover:text-white"
              }`}
            >
              {stage}
            </button>
          ))}
        </div>

        {categoryOptions.length > 1 && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-white/40 font-mono mr-1">Category:</span>
            {categoryOptions.map((cat) => (
              <button
                key={cat}
                onClick={() => setSelectedCategory(cat)}
                className={`px-3 py-1 rounded-full text-xs font-mono transition-all ${
                  selectedCategory === cat
                    ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/40 shadow-sm"
                    : "bg-white/[0.04] text-white/50 border border-white/[0.06] hover:text-white"
                }`}
              >
                {cat}
              </button>
            ))}
          </div>
        )}

        {/* Content */}
        {error ? (
          <GlassCard className="p-8 text-center">
            <p className="text-sm text-rose-400">{error}</p>
          </GlassCard>
        ) : loading ? (
          <GlassCard className="p-0 overflow-hidden">
            <div className="p-4 space-y-3">
              {Array.from({ length: 6 }).map((_, idx) => (
                <div key={idx} className="h-12 rounded-xl bg-white/[0.04] animate-pulse" />
              ))}
            </div>
          </GlassCard>
        ) : (
          <DataTable
            columns={columns}
            data={trends}
            searchPlaceholder="Filter trends by keyword..."
            searchKey="name"
            onRowClick={(row) => router.push(`/trends/${row.id}`)}
            emptyMessage="No trends found yet."
          />
        )}
      </div>
    </AppShell>
  );
}
