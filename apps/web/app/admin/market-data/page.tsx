"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Database, Loader2 } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { useRequireSession } from "@/lib/session";
import { ApiError, listMarketCaptures, MarketCapture } from "@/lib/api";
import { count } from "@/lib/utils";

const SOURCE: Record<MarketCapture["source"], string> = { scraper: "product scraper", collector: "our collector", apify: "Apify", upload: "manual upload" };

export default function AdminMarketDataPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const token = session?.accessToken;
  const [captures, setCaptures] = useState<MarketCapture[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      setCaptures(await listMarketCaptures(token));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load the market data.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { if (ready) void load(); }, [ready, load]);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Database className="h-3.5 w-3.5" /> MARKET DATA</div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white">Marketplace listings</h1>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            What is stored from marketplace pages: the product scraper&apos;s daily files in S3 (Amazon charts and marketplace searches such as
            Flipkart, Ajio, Nykaa and Croma) and our own collectors (Flipkart category pages). A marketplace appears here once the scraper
            publishes it; switch a source on or off in Admin → Sources.
          </p>
        </div>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
        <GlassCard className="overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="text-[11px] uppercase tracking-wider text-white/40">
              <tr><th className="px-4 py-3">Captured</th><th className="px-4 py-3">Marketplace</th><th className="px-4 py-3">Country</th><th className="px-4 py-3">From</th><th className="px-4 py-3">Phrases / categories</th><th className="px-4 py-3">Products</th></tr>
            </thead>
            <tbody>
              {loading ? (
                <tr><td colSpan={6} className="px-4 py-6 text-white/45"><Loader2 className="inline h-4 w-4 animate-spin" /> Loading…</td></tr>
              ) : captures.length === 0 ? (
                <tr><td colSpan={6} className="px-4 py-6 text-white/45">Nothing captured in the last 90 days.</td></tr>
              ) : captures.map((c) => (
                <tr key={`${c.captured_on}${c.marketplace}${c.country}${c.source}`} className="border-t border-white/[0.06]">
                  <td className="px-4 py-3 text-white/80">{c.captured_on}</td>
                  <td className="px-4 py-3 font-medium text-white">{c.marketplace}</td>
                  <td className="px-4 py-3 text-white/60">{c.country}</td>
                  <td className="px-4 py-3 text-xs text-white/50">{SOURCE[c.source] ?? c.source}</td>
                  <td className="px-4 py-3 font-mono text-white/80">{count(c.queries)}</td>
                  <td className="px-4 py-3 font-mono text-white/80">{count(c.rows)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </GlassCard>
      </div>
    </AppShell>
  );
}
