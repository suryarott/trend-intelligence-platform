"use client";

import React, { useEffect, useState } from "react";
import { Lightbulb, Loader2 } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { DiscoveryList } from "@/components/DiscoveryList";
import { ApiError, Discovery, getDiscovery } from "@/lib/api";
import { useRequireSession } from "@/lib/session";

export default function DiscoverPage() {
  const { session, ready } = useRequireSession();
  const [data, setData] = useState<Discovery | null>(null);
  const [error, setError] = useState<string | null>(null);

  const token = session?.accessToken;
  useEffect(() => {
    if (!token) return;
    getDiscovery(token)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the searches. Try again."));
  }, [token]);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Lightbulb className="h-3.5 w-3.5" />
            <span>DISCOVER</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">What shoppers search for more, next to your products</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            Google’s rising related searches for each of your product phrases over the last 14 days, and for the market
            ideas of your industries. The percentage is Google’s own measure against the prior period: on a small base
            a big percentage can be a handful of searches. “Seen” counts the days our collector recorded the search; each
            phrase is asked about in turn, so one day is common. These are searches, not sales: a rising search is a lead
            to check, not a forecast. Under each phrase you may also see the Amazon listings that sell fast for how long they have been collecting reviews.
          </p>
        </div>

        {error && <div className="text-sm text-rose-300">{error}</div>}
        {!data && !error && (
          <div className="flex items-center gap-2 text-sm text-white/50">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading the rising searches…
          </div>
        )}
        {data && <DiscoveryList data={data} />}
      </div>
    </AppShell>
  );
}
