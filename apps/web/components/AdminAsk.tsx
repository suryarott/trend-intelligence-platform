"use client";

import React, { useEffect, useState } from "react";
import { Loader2, ThumbsDown, ThumbsUp } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { AdminAskReport, ApiError, AskStatus, getAdminAsk } from "@/lib/api";
import { cn, formatRelativeTime } from "@/lib/utils";

const WINDOWS = [1, 7, 30];

const STATUS: Record<AskStatus, { label: string; tone: string }> = {
  answered: { label: "Answered", tone: "text-emerald-300" },
  no_answer: { label: "No answer", tone: "text-amber-300" },
  not_enough_data: { label: "Not enough data", tone: "text-amber-300" },
  limit_reached: { label: "Limit reached", tone: "text-white/50" },
  unavailable: { label: "Unavailable", tone: "text-rose-300" },
};

const percent = (rate: number) => `${Math.round(rate * 100)}%`;

/** Platform admins: Ask questions, refusals and ratings across this market's clients (apps/api/app/routers/admin_ask.py). */
export function AdminAsk({ token }: { token: string }) {
  const [days, setDays] = useState(7);
  const [report, setReport] = useState<AdminAskReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setReport(null);
    setError(null);
    getAdminAsk(token, days)
      .then(setReport)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the Ask report."));
  }, [token, days]);

  return (
    <div className="space-y-4">
      <div className="flex gap-1">
        {WINDOWS.map((d) => (
          <button
            key={d}
            onClick={() => setDays(d)}
            className={cn("rounded-lg px-3 py-1.5 text-xs font-medium", d === days ? "bg-teal-500/15 text-teal-200" : "text-white/50 hover:text-white/80")}
          >
            {d === 1 ? "24 hours" : `${d} days`}
          </button>
        ))}
      </div>

      {error && <p className="text-sm text-rose-300" role="alert">{error}</p>}
      {!report && !error && <Loader2 className="h-5 w-5 animate-spin text-white/40" aria-label="Loading" />}

      {report && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <GlassCard className="p-4"><p className="text-lg font-bold text-white">{report.questions} questions</p>
              <p className="text-xs text-white/50">{report.answered} answered</p></GlassCard>
            <GlassCard className="p-4"><p className="text-lg font-bold text-white">{report.refusal_rate === null ? "–" : `${percent(report.refusal_rate)} refused`}</p>
              <p className="text-xs text-white/50">{report.not_enough_data} not enough data, {report.no_answer} no answer</p></GlassCard>
            <GlassCard className="p-4"><p className="text-lg font-bold text-white">{report.thumbs_down} of {report.rated} rated down</p>
              <p className="text-xs text-white/50">{report.thumbs_down_rate === null ? "nothing rated yet" : `${percent(report.thumbs_down_rate)} of rated answers`}</p></GlassCard>
            <GlassCard className="p-4"><p className="text-lg font-bold text-white">{report.p95_latency_ms === null ? "–" : `${(report.p95_latency_ms / 1000).toFixed(1)} s`}</p>
              <p className="text-xs text-white/50">p95 time to answer; {report.limit_reached} limit reached, {report.unavailable} unavailable</p></GlassCard>
          </div>

          {report.recent.length === 0 ? (
            <p className="text-sm text-white/50">No questions in the last {report.window_days === 1 ? "24 hours" : `${report.window_days} days`}.</p>
          ) : (
            <GlassCard className="overflow-x-auto p-0">
              <table className="w-full text-left text-xs">
                <thead className="text-white/40">
                  <tr><th className="p-3">When</th><th className="p-3">Client</th><th className="p-3">Question and answer</th><th className="p-3">Result</th><th className="p-3">Rating</th></tr>
                </thead>
                <tbody>
                  {report.recent.map((q, i) => (
                    <tr key={i} className="border-t border-white/5 align-top">
                      <td className="whitespace-nowrap p-3 text-white/50">{formatRelativeTime(q.created_at)}</td>
                      <td className="p-3 text-white/80">{q.organization_name}</td>
                      <td className="p-3">
                        <p className="text-white">{q.question}</p>
                        {q.answer && <p className="mt-1 text-white/50">{q.answer}</p>}
                      </td>
                      <td className={cn("whitespace-nowrap p-3", STATUS[q.status].tone)}>{STATUS[q.status].label}<span className="block text-white/30">{q.latency_ms} ms</span></td>
                      <td className="p-3">
                        {q.helpful === true && <ThumbsUp className="h-3.5 w-3.5 text-emerald-300" aria-label="Rated helpful" />}
                        {q.helpful === false && <ThumbsDown className="h-3.5 w-3.5 text-rose-300" aria-label="Rated down" />}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </GlassCard>
          )}
        </>
      )}
    </div>
  );
}
