"use client";

import React from "react";
import { Tag } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { CompetitorStoresCard } from "@/components/CompetitorStores";
import { PricingOverview } from "@/components/PricingOverview";
import { useRequireSession } from "@/lib/session";

export default function PricingPage() {
  const { session, ready } = useRequireSession();
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Tag className="h-3.5 w-3.5" />
            <span>PRICING</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Where your prices sit against the market</h1>
          <p className="text-xs text-white/50 max-w-3xl">Your prices against the offers on Google Shopping, read every week.</p>
        </div>
        <CompetitorStoresCard token={session.accessToken} />
        <PricingOverview token={session.accessToken} role={session.role} />
      </div>
    </AppShell>
  );
}
