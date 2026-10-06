"use client";

import React, { useState } from "react";
import { AppShell } from "@/components/AppShell";
import { AccuracyPanel, BuyListPanel, ChangesPanel, DownloadButton, ScorecardPanel } from "@/components/BuyList";
import { DemandEvents } from "@/components/DemandEvents";
import { ShoppingCart } from "lucide-react";
import { ApiError, downloadBuyListCsv } from "@/lib/api";
import { useRequireSession } from "@/lib/session";

const TABS = [
  { id: "list", label: "Buy list" },
  { id: "accuracy", label: "Forecast accuracy" },
  { id: "changes", label: "Your changes" },
] as const;

/** What to order, and by when: each product's restock quantity and the last day to place it, most urgent first. The
 *  numbers come from the client's own sales, stock and lead times, pushed up when a trend is lifting demand. */
export default function BuyListPage() {
  const { session, ready } = useRequireSession();
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("list");
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function download() {
    if (!session) return;
    setDownloading(true);
    setError(null);
    try {
      await downloadBuyListCsv(session.accessToken);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not download the buy list.");
    } finally {
      setDownloading(false);
    }
  }

  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <ShoppingCart className="h-3.5 w-3.5" />
              <span>REPLENISHMENT</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Buy List</h1>
            <p className="text-xs text-white/50">What to order, how many, and the last day to order it, most urgent first.</p>
          </div>
          <DownloadButton onClick={download} busy={downloading} />
        </div>

        {error && <p className="text-sm text-rose-400">{error}</p>}

        <div role="tablist" className="flex gap-1 border-b border-white/[0.06]">
          {TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={tab === t.id}
              onClick={() => setTab(t.id)}
              className={`px-4 py-2 text-xs font-medium border-b-2 -mb-px ${tab === t.id ? "border-teal-400 text-white" : "border-transparent text-white/50 hover:text-white"}`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {tab === "list" && (
          <>
            <DemandEvents token={session.accessToken} role={session.role} />
            <BuyListPanel token={session.accessToken} role={session.role} />
          </>
        )}
        {tab === "accuracy" && (
          <>
            <ScorecardPanel token={session.accessToken} />
            <AccuracyPanel token={session.accessToken} />
          </>
        )}
        {tab === "changes" && <ChangesPanel token={session.accessToken} />}
      </div>
    </AppShell>
  );
}
