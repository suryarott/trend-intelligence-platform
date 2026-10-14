"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Download, ExternalLink, Loader2, TrendingUp } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, downloadUpsideCsv, getUpside, resetUpsideCost, setUpsideCost, Upside, UpsideItem } from "@/lib/api";

const n = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: 0 });
const usd = (value: number) => `$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const PLATFORM: Record<string, string> = { tiktok: "TikTok", instagram: "Instagram" };
const SHOWN = 12;

/** One line each for what a part rests on, so the score can be checked. */
export function salesLine(item: UpsideItem): string {
  const bits: string[] = [];
  const bought = item.bought_past_month, before = item.bought_before;
  if (bought != null) bits.push(before ? `${n(bought)} bought last month, ${bought > before ? "up from" : bought < before ? "down from" : "same as"} ${n(before)}` : `${n(bought)} bought last month`);
  if (item.reviews_per_day != null && item.reviews_per_day > 0) bits.push(`+${item.reviews_per_day} reviews a day`);
  if (item.chart_rank != null) bits.push(`#${item.chart_rank} in ${item.chart}${item.chart_change ? (item.chart_change > 0 ? `, up ${item.chart_change} places` : `, down ${-item.chart_change} places`) : item.new_on_chart ? ", new on the chart" : ""}`);
  return bits.join(" · ") || "No sales figures yet";
}

export function viralityLine(item: UpsideItem): string {
  const bits = Object.entries(item.social_growth_pct).sort((a, b) => b[1] - a[1]).map(([p, pct]) => `${PLATFORM[p] ?? p} posts ${pct > 0 ? "+" : ""}${pct.toFixed(1)}% a week`);
  if (item.views_per_day != null) bits.push(`${n(item.views_per_day)} video views a day`);
  if (item.creator_mentions) bits.push(`posted by ${item.creator_mentions} tracked creator${item.creator_mentions === 1 ? "" : "s"} (${item.mentioned_by.map((h) => `@${h}`).join(", ")})`);
  return bits.join(" · ") || "No social reading yet (counted as average)";
}

export function returnsLine(item: UpsideItem): string {
  if (item.price == null || item.unit_margin == null) return "No price yet";
  const unit = `${usd(item.price)} − ${usd(item.referral_fee ?? 0)} referral − ${usd(item.fulfilment_fee ?? 0)} fulfilment − ${usd(item.supplier_cost ?? 0)} supplier = ${usd(item.unit_margin)} a unit`;
  return item.monthly_upside != null ? `${unit} × ${n(item.bought_past_month ?? 0)} = about ${usd(item.monthly_upside)} a month` : `${unit} (monthly sales unknown: counted as average)`;
}

function Part({ label, value, line }: { label: string; value: number | null; line: string }) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span className="text-white/55">{label}</span>
        <span className="font-mono text-white/80">{value == null ? "no data" : `${value}/100`}</span>
      </div>
      <div className="h-1 overflow-hidden rounded-full bg-white/10" role="progressbar" aria-label={`${label} part`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value ?? 50}>
        <div className={`h-full rounded-full ${value == null ? "bg-white/20" : "bg-teal-400"}`} style={{ width: `${value ?? 50}%` }} />
      </div>
      <p className="text-[11px] leading-4 text-white/45">{line}</p>
    </div>
  );
}

function CostEditor({ item, token, onSaved }: { item: UpsideItem; token: string; onSaved: () => void }) {
  const [value, setValue] = useState(item.supplier_cost?.toFixed(2) ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the cost.");
    } finally {
      setBusy(false);
    }
  };
  const cost = Number(value);
  return (
    <form className="flex flex-wrap items-center gap-2 text-[11px]" onSubmit={(e) => { e.preventDefault(); if (Number.isFinite(cost) && cost >= 0) void run(() => setUpsideCost(token, item.asin, cost)); }}>
      <label className="flex items-center gap-1.5 text-white/50">
        Your supplier cost $
        <input aria-label={`Supplier cost for ${item.title}`} type="number" min="0" step="0.01" value={value} onChange={(e) => setValue(e.target.value)} className="w-20 rounded-md border border-white/10 bg-black/30 px-2 py-1 text-white" />
      </label>
      <button type="submit" disabled={busy || value === "" || !Number.isFinite(cost) || cost < 0} className="rounded-md border border-teal-400/30 px-2 py-1 text-teal-200 disabled:opacity-40">{busy ? <Loader2 className="h-3 w-3 animate-spin" /> : "Save"}</button>
      {item.cost_is_default ? <span className="text-white/35">assumed 30% of the price</span> : <button type="button" disabled={busy} onClick={() => void run(() => resetUpsideCost(token, item.asin))} className="text-white/45 underline">use 30% again</button>}
      {error && <span className="text-rose-300">{error}</span>}
    </form>
  );
}

export function UpsideList({ token }: { token: string }) {
  const [data, setData] = useState<Upside | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const load = useCallback(() => {
    getUpside(token).then((value) => { setData(value); setError(null); }).catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the products with upside."));
  }, [token]);
  useEffect(() => { load(); }, [load]);

  const items = data ? (all ? data.items : data.items.slice(0, SHOWN)) : [];
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="max-w-3xl">
          <h2 className="flex items-center gap-2 text-base font-semibold text-white"><TrendingUp className="h-4 w-4 text-teal-300" />Products with upside in your industries</h2>
          <p className="text-xs leading-5 text-white/50">
            Products selling in {data?.industries.length ? data.industries.join(", ") : "your industries"}, whether or not you sell them. The score is three equal parts:
            sales speed, virality and estimated returns, each ranked against the other products here; a part with no data counts as average.
            Fees, your supplier cost and Amazon&apos;s rounded monthly sales make the returns an estimate, and the score has not yet been checked against what happened next.
          </p>
        </div>
        {data && data.items.length > 0 && (
          <button type="button" disabled={downloading} onClick={() => { setDownloading(true); downloadUpsideCsv(token).catch(() => setError("Could not download the spreadsheet.")).finally(() => setDownloading(false)); }} className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-white/70 hover:text-white disabled:opacity-50">
            {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />} Download spreadsheet
          </button>
        )}
      </div>
      {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
      {!data && !error && <div className="grid gap-4 md:grid-cols-2">{[0, 1].map((i) => <GlassCard key={i} className="h-56 animate-pulse p-6"><span /></GlassCard>)}</div>}
      {data && data.items.length === 0 && (
        <GlassCard className="p-6 text-sm text-white/55">
          {data.industries.length ? "No market products collected for your industries yet. They appear once the weekly Amazon Best Sellers and market-idea searches have run." : "Choose your industries in your organization settings to see the products selling in them."}
        </GlassCard>
      )}
      {items.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2">
          {items.map((item) => (
            <GlassCard key={item.asin} className="flex flex-col gap-3 p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <a href={item.url} target="_blank" rel="noopener noreferrer" title={item.title} className="line-clamp-2 text-sm font-semibold leading-5 text-white hover:text-teal-200">{item.title} <ExternalLink className="inline h-3 w-3" /></a>
                  <p className="mt-1 text-[11px] text-white/40">{item.phrase ? `Found under “${item.phrase}”` : item.chart ? `On the ${item.chart} Best Sellers chart` : "Amazon US"}{item.price != null ? ` · ${usd(item.price)}` : ""}</p>
                </div>
                <div className="shrink-0 text-right">
                  <div className="text-2xl font-bold text-white">{item.score}<span className="text-xs font-normal text-white/35">/100</span></div>
                  <div className="text-[10px] text-amber-200/70" title="The score has not yet been compared with what happened 28 days later.">not yet checked</div>
                </div>
              </div>
              <div className="space-y-2.5 border-t border-white/[0.06] pt-3">
                <Part label="Sales speed" value={item.sales_speed} line={salesLine(item)} />
                <Part label="Virality" value={item.virality} line={viralityLine(item)} />
                <Part label="Est. returns" value={item.returns} line={returnsLine(item)} />
              </div>
              <div className="mt-auto border-t border-white/[0.06] pt-3"><CostEditor item={item} token={token} onSaved={load} /></div>
            </GlassCard>
          ))}
        </div>
      )}
      {data && data.items.length > SHOWN && (
        <button type="button" onClick={() => setAll(!all)} className="text-xs text-teal-300 hover:text-teal-200">{all ? "Show fewer" : `Show all ${data.items.length}`}</button>
      )}
    </section>
  );
}
