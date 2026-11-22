"use client";

import React from "react";
import { Trophy } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { ScorecardPanel } from "@/components/BuyList";
import { ResultsPanel } from "@/components/Results";
import { useRequireSession } from "@/lib/session";

/** The client's results: stockouts avoided and extra stock sold down, month by month, then the full Scorecard of what we
 *  actually said. Read-only, for anyone in the organization. */
export default function ResultsPage() {
  const { session, ready } = useRequireSession();
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Trophy className="h-3.5 w-3.5" />
            <span>RESULTS</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Your results</h1>
          <p className="text-xs text-white/50">What our warnings and recommendations were worth, scored against what really happened.</p>
        </div>
        <ResultsPanel token={session.accessToken} />
        <ScorecardPanel token={session.accessToken} />
      </div>
    </AppShell>
  );
}
