"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Database, Download, Loader2, Upload } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { useRequireSession } from "@/lib/session";
import { ApiError, downloadMarketTemplate, listMarketCaptures, MarketCapture, MarketUploadResult, uploadMarketListings } from "@/lib/api";
import { count } from "@/lib/utils";

const SOURCE: Record<MarketCapture["source"], string> = { upload: "manual upload", collector: "our collector", apify: "Apify" };

export default function AdminMarketDataPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const token = session?.accessToken;
  const [captures, setCaptures] = useState<MarketCapture[]>([]);
  const [loading, setLoading] = useState(true);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<MarketUploadResult | null>(null);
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

  const upload = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!token || !file) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await uploadMarketListings(token, file));
      setFile(null);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The upload failed.");
    } finally {
      setBusy(false);
    }
  };

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Database className="h-3.5 w-3.5" /> MARKET DATA</div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white">Marketplace listings</h1>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            Upload listing pages captured from marketplaces our collectors cannot read, such as Meesho, Ajio, TataCliq or quick-commerce apps: one row
            per product on a search, category, best-seller or new-arrivals page. Capture the same phrases and categories every week so rank and price
            changes show. Every row is checked: bad rows are listed by line and left out, the rest are saved, and uploading the same capture twice adds
            nothing. Short facts only: no review text, reviewer names or anything behind a login.
          </p>
        </div>

        <GlassCard className="p-5">
          <form onSubmit={upload} className="flex flex-wrap items-end gap-3 text-sm">
            <label className="min-w-[260px] flex-1 space-y-1">
              <span className="block text-xs text-white/50">Listing snapshot CSV</span>
              <input aria-label="Market data file" type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="block w-full text-xs text-white/70 file:mr-3 file:rounded-md file:border-0 file:bg-white/10 file:px-3 file:py-2 file:text-white" />
            </label>
            <button type="submit" disabled={busy || !file} className="inline-flex items-center gap-1.5 rounded-lg bg-teal-500 px-4 py-2 font-medium text-[#071016] disabled:opacity-50">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />} Upload
            </button>
            <button type="button" onClick={() => token && void downloadMarketTemplate(token).catch(() => setError("Could not download the template."))} className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-2 text-xs text-white/70">
              <Download className="h-3.5 w-3.5" /> Template
            </button>
          </form>
          {result && (
            <div className="mt-4 space-y-2 text-xs" role="status">
              <p className="text-teal-300">
                {result.filename}: {count(result.read)} rows read, {count(result.inserted)} saved
                {result.already_stored ? `, ${count(result.already_stored)} already saved before` : ""}
                {result.duplicates ? `, ${count(result.duplicates)} repeated in the file` : ""}
                {result.rejected ? `, ${count(result.rejected)} left out` : ""}.
              </p>
              {result.errors.length > 0 && (
                <ul className="max-h-48 space-y-0.5 overflow-y-auto rounded-md bg-black/30 p-3 font-mono text-[11px] text-amber-200">
                  {result.errors.map((e) => <li key={`${e.line}${e.message}`}>line {e.line}: {e.message}</li>)}
                  {result.rejected > result.errors.length && <li className="text-white/40">…and {result.rejected - result.errors.length} more</li>}
                </ul>
              )}
            </div>
          )}
        </GlassCard>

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
                  <td className="px-4 py-3 text-xs text-white/50">{SOURCE[c.source]}</td>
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
