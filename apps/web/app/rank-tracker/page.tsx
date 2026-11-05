"use client";

import React from "react";
import { Target } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { RankTracker } from "@/components/RankTracker";
import { useRequireSession } from "@/lib/session";

export default function RankTrackerPage() {
  const { session, ready } = useRequireSession();
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Target className="h-3.5 w-3.5" />
            <span>RANK TRACKER</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Where your listings rank on Amazon</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            For each product, its place in Amazon search under the phrases you track, how it moved this week, how much each phrase is searched,
            and its history.
          </p>
        </div>
        <RankTracker token={session.accessToken} />
      </div>
    </AppShell>
  );
}
