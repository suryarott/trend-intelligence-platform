"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { ShopifyConnect } from "@/components/ShopifyConnect";
import { AlertCircle, BarChart3, CheckCircle2, Download, Loader2, Upload } from "lucide-react";
import { ApiError, SalesSummary, SalesUpload, getSalesSummary, getSalesUpload, uploadSales } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { formatNumber } from "@/lib/utils";

// Kept in step with apps/api/app/tasks/sales.py.
const TEMPLATE_CSV =
  "date,sku,units_sold,revenue,discount,sales_channel,returns,promo\n" +
  "2026-09-01,TR2-BLK-10,14,1260.00,0,online,1,\n" +
  "2026-09-01,RS-GRY-9,6,270.00,15.00,retail,0,Labor Day sale\n";

function downloadTemplate() {
  const url = URL.createObjectURL(new Blob([TEMPLATE_CSV], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "sales-template.csv";
  a.click();
  URL.revokeObjectURL(url);
}

function Stat({ label, value, sub }: { label: string; value: React.ReactNode; sub?: string }) {
  return (
    <GlassCard className="p-5">
      <p className="text-[11px] font-mono uppercase tracking-wider text-white/40">{label}</p>
      <p className="mt-1 text-2xl font-extrabold text-white">{value}</p>
      {sub && <p className="text-[11px] text-white/40 mt-0.5">{sub}</p>}
    </GlassCard>
  );
}

/** Where a client gives us sales history — the input forecasting needs.
 * Shows how much history exists, whether it clears the 8-week bar, and
 * which SKUs don't match a catalog product yet. */
export default function SalesDataPage() {
  const { session, ready } = useRequireSession();
  const fileRef = useRef<HTMLInputElement>(null);
  const [summary, setSummary] = useState<SalesSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [upload, setUpload] = useState<SalesUpload | null>(null);
  const [uploading, setUploading] = useState(false);

  const load = useCallback(async () => {
    if (!session) return;
    try {
      setSummary(await getSalesSummary(session.accessToken));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load sales data.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (ready && session) load();
  }, [ready, session, load]);

  useEffect(() => {
    if (!session || !upload || (upload.status !== "pending" && upload.status !== "processing")) return;
    const timer = setTimeout(async () => {
      try {
        const next = await getSalesUpload(session.accessToken, upload.id);
        setUpload(next);
        if (next.status === "completed" || next.status === "failed") load();
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to check upload status.");
      }
    }, 1500);
    return () => clearTimeout(timer);
  }, [session, upload, load]);

  async function handleFile(file: File) {
    if (!session) return;
    setUploading(true);
    setError(null);
    try {
      setUpload(await uploadSales(session.accessToken, file));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  if (!ready) return null;
  const inFlight = upload && (upload.status === "pending" || upload.status === "processing");
  const readinessPct = summary ? Math.min(100, (summary.weeks_of_history / 8) * 100) : 0;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <BarChart3 className="h-3.5 w-3.5" />
              <span>SALES HISTORY</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Sales Data</h1>
            <p className="text-xs text-white/50">
              Daily units sold per SKU. Forecasts start after 8 weeks of sales. Amazon.in All Orders reports and
              Flipkart Sales Reports (saved as CSV) upload as they are.
            </p>
          </div>
          <div className="flex gap-2">
            <button
              onClick={downloadTemplate}
              className="flex items-center gap-2 px-4 py-2 rounded-xl border border-white/[0.1] text-xs text-white/70 hover:text-white"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Template</span>
            </button>
            <button
              onClick={() => fileRef.current?.click()}
              disabled={uploading || !!inFlight}
              className="flex items-center gap-2 px-4 py-2 rounded-xl bg-teal-400 text-slate-950 text-xs font-bold hover:bg-teal-300 disabled:opacity-50"
            >
              {uploading || inFlight ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
              <span>{uploading ? "Uploading…" : inFlight ? "Processing…" : "Upload sales CSV"}</span>
            </button>
            <input
              ref={fileRef}
              type="file"
              accept=".csv,.txt,.tsv,text/csv,text/plain,text/tab-separated-values"
              className="hidden"
              onChange={(e) => e.target.files?.[0] && handleFile(e.target.files[0])}
            />
          </div>
        </div>

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
            <AlertCircle className="h-4 w-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {upload && !inFlight && (
          <GlassCard className="p-4 space-y-1.5 text-xs">
            <p className={upload.status === "completed" ? "text-emerald-300" : "text-rose-300"}>
              {upload.status === "completed" ? (
                <>
                  <CheckCircle2 className="inline h-3.5 w-3.5 mr-1" />
                  {upload.filename}: {upload.success_count} of {upload.total_rows} rows imported
                </>
              ) : (
                `${upload.filename}: import failed`
              )}
            </p>
            {(upload.errors ?? []).slice(0, 15).map((e, i) => (
              <p key={i} className={e.severity === "error" ? "text-rose-300/80" : "text-amber-200/80"}>
                {e.message}
              </p>
            ))}
          </GlassCard>
        )}

        {loading || !summary ? (
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="h-24 rounded-2xl bg-white/[0.04] animate-pulse" />
            ))}
          </div>
        ) : (
          <>
            <GlassCard variant="glow" className="p-5 space-y-3">
              <div className="flex items-center justify-between">
                <p className="text-sm font-semibold text-white">Forecasting readiness</p>
                {summary.forecasting_ready ? (
                  <StatusBadge label="Ready" variant="emerald" />
                ) : (
                  <StatusBadge label={`${summary.weeks_until_ready} weeks to go`} variant="amber" />
                )}
              </div>
              <div className="h-2 rounded-full bg-white/[0.06] overflow-hidden">
                <div className="h-full bg-gradient-to-r from-teal-400 to-indigo-500" style={{ width: `${readinessPct}%` }} />
              </div>
              <p className="text-xs text-white/50">
                {summary.weeks_of_history} of 8 weeks of history
                {summary.first_date && summary.last_date && ` (${summary.first_date} → ${summary.last_date})`}. Uploading
                older history gets you there faster. Re-uploading overlapping days replaces them; nothing is counted twice.
              </p>
            </GlassCard>

            {session && <ShopifyConnect token={session.accessToken} />}

            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              <Stat label="Days recorded" value={formatNumber(summary.days_recorded)} sub="SKU-day rows" />
              <Stat label="Units, last 30 days" value={formatNumber(summary.units_last_30_days)} />
              <Stat label="SKUs with sales" value={summary.skus} sub={`${summary.matched_skus} matched to products`} />
              <Stat
                label="Unmatched SKUs"
                value={<span className={summary.unmatched_sku_count ? "text-amber-300" : ""}>{summary.unmatched_sku_count}</span>}
                sub="not in your catalog yet"
              />
            </div>

            {summary.unmatched_sku_count > 0 && (
              <GlassCard className="p-5 space-y-2">
                <p className="text-sm font-semibold text-white">Sales with no matching product</p>
                <p className="text-xs text-white/50">
                  These sales are kept, but can&apos;t inform a product&apos;s forecast until a product with the same SKU
                  exists. Add them in <Link href="/catalog" className="text-teal-300 hover:underline">Product Catalog</Link>{" "}
                  (with the <code>sku</code> column) and they link automatically.
                </p>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {summary.unmatched_skus.map((sku) => (
                    <span key={sku} className="font-mono text-[11px] px-2 py-0.5 rounded bg-amber-500/10 text-amber-200">
                      {sku}
                    </span>
                  ))}
                  {summary.unmatched_sku_count > summary.unmatched_skus.length && (
                    <span className="text-[11px] text-white/40">
                      +{summary.unmatched_sku_count - summary.unmatched_skus.length} more
                    </span>
                  )}
                </div>
              </GlassCard>
            )}

            <GlassCard className="p-5 space-y-3">
              <p className="text-sm font-semibold text-white">Recent uploads</p>
              {summary.recent_uploads.length === 0 ? (
                <p className="text-xs text-white/40">
                  No sales uploaded yet. Columns: <code>date</code> (YYYY-MM-DD), <code>sku</code>,{" "}
                  <code>units_sold</code>; optional <code>revenue</code>, <code>discount</code>, <code>sales_channel</code>,{" "}
                  <code>returns</code> (units sent back) and <code>promo</code> (a promotion name, or yes/no). Exports from your shop
                  system work as they are: common column names and date styles are recognised. Returns come off the demand, and
                  promotion weeks are kept apart so a sale does not pass for normal demand.
                </p>
              ) : (
                <ul className="divide-y divide-white/[0.05] text-xs">
                  {summary.recent_uploads.map((u) => (
                    <li key={u.id} className="flex items-center justify-between py-2">
                      <span className="text-white/80">{u.filename}</span>
                      <span className="text-white/40">
                        {u.success_count} rows{u.error_count ? `, ${u.error_count} errors` : ""} ·{" "}
                        {u.created_at ? new Date(u.created_at).toLocaleDateString() : ""} · {u.status}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </GlassCard>
          </>
        )}
      </div>
    </AppShell>
  );
}
