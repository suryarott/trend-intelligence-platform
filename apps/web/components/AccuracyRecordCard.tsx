"use client";

import React, { useEffect, useState } from "react";
import { GlassCard } from "./GlassCard";
import { AccuracyRecord, ApiError, getAccuracyRecord } from "@/lib/api";
import { share } from "@/lib/utils";

/** "11 of 14 orders about right", or how far the record still is from being worth showing. */
export function recordLine(r: AccuracyRecord): string {
  if (!r.ready) {
    return `Not enough data yet: ${r.weeks} of ${r.min_weeks} weeks and ${r.judged} of ${r.min_judged} judged orders so far.`;
  }
  return `${r.right_sized} of ${r.judged} restock quantities were about right (within ${r.tolerance_pct}% of the need), over ${r.weeks} weeks and ${r.clients} client${r.clients === 1 ? "" : "s"}.`;
}

/** The pooled, anonymous accuracy record across every client: what a prospect can be told, once it rests on enough orders. */
export function AccuracyRecordCard({ token }: { token: string }) {
  const [record, setRecord] = useState<AccuracyRecord | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getAccuracyRecord(token).then(setRecord).catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the accuracy record."));
  }, [token]);

  if (error) return <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>;
  if (!record) return <div className="h-24 animate-pulse rounded-2xl bg-white/[0.04]" />;
  return (
    <GlassCard className="p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-sm font-semibold text-white">Accuracy record (all clients, anonymous)</h2>
        {record.ready && <span className="text-2xl font-bold tabular-nums text-teal-300">{share(record.pct_right)}</span>}
      </div>
      <p className="mt-1 text-xs text-white/60">{recordLine(record)}</p>
      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-white/45 tabular-nums">
        <span>About right {record.right_sized}</span>
        <span>Too little {record.too_little}</span>
        <span>Too much {record.too_much}</span>
        <span>Ran out, need unknown {record.unclear}</span>
        {record.ready && record.improvement_pct !== null && <span>Forecast miss {record.improvement_pct}% below a plain 4-week average</span>}
      </div>
    </GlassCard>
  );
}
