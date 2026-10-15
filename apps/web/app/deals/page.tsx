"use client";

import React from "react";
import { BadgePercent } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { DealsList } from "@/components/DealsList";
import { useRequireSession } from "@/lib/session";

export default function DealsPage() {
  const { session, ready } = useRequireSession();
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <BadgePercent className="h-3.5 w-3.5" />
            <span>DEALS</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Deals in your market</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            Each of your products with a competitor on a deal, the deals themselves, and one line on what you could do; then deals outside your catalog that are pulling in
            buyers. Set up an alert on the Alert Rules screen to be told when a competitor marks down a product you follow.
          </p>
        </div>
        <DealsList token={session.accessToken} />
      </div>
    </AppShell>
  );
}
