"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Check, ExternalLink, Loader2, Plus, RotateCcw, Store, X } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { useRequireSession } from "@/lib/session";
import {
  addCompetitorStore, ApiError, CompetitorStore, listCompetitorStores, StoreStatus, StoreUpdate, updateCompetitorStore,
} from "@/lib/api";
import { count } from "@/lib/utils";

const STATUSES: { value: StoreStatus; label: string }[] = [
  { value: "pending", label: "Waiting for review" },
  { value: "approved", label: "Read weekly" },
  { value: "rejected", label: "Rejected" },
];
const KIND: Record<CompetitorStore["kind"], string> = { unknown: "not read yet", shopify: "Shopify", generic: "product pages" };

function day(iso: string | null) {
  return iso ? iso.slice(0, 10) : null;
}

function health(s: CompetitorStore) {
  if (s.blocked_at) return { text: `dropped ${day(s.blocked_at)}: ${s.last_error ?? "blocked"}`, tone: "text-rose-300" };
  if (s.robots_allows === false) return { text: "robots.txt disallows it", tone: "text-rose-300" };
  if (s.consecutive_failures > 0) return { text: `${s.consecutive_failures} failed read(s): ${s.last_error ?? ""}`, tone: "text-amber-300" };
  if (s.unfinished) return { text: "unfinished, resumes next run", tone: "text-amber-200" };
  return { text: s.last_crawled_at ? "ok" : "—", tone: "text-white/45" };
}

function StoreSettings({ store, busy, save }: { store: CompetitorStore; busy: boolean; save: (body: StoreUpdate) => Promise<void> }) {
  const [pattern, setPattern] = useState(store.product_url_pattern ?? "");
  const [locale, setLocale] = useState(store.locale_path ?? "");
  const changed = pattern !== (store.product_url_pattern ?? "") || locale !== (store.locale_path ?? "");
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      <input aria-label={`Product link pattern for ${store.domain}`} value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder="product link pattern (regex), e.g. /p/" className="w-56 rounded-md border border-white/10 bg-black/30 px-2 py-1 font-mono text-white placeholder:text-white/25" />
      <input aria-label={`Locale path for ${store.domain}`} value={locale} onChange={(e) => setLocale(e.target.value)} placeholder="locale path, e.g. /us/en/" className="w-40 rounded-md border border-white/10 bg-black/30 px-2 py-1 font-mono text-white placeholder:text-white/25" />
      {changed && <button type="button" disabled={busy} onClick={() => void save({ product_url_pattern: pattern, locale_path: locale })} className="rounded-md border border-teal-400/30 px-2 py-1 text-teal-200 disabled:opacity-40">Save</button>}
    </div>
  );
}

export default function AdminStoresPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const token = session?.accessToken;
  const [status, setStatus] = useState<StoreStatus>("pending");
  const [data, setData] = useState<{ stores: CompetitorStore[]; counts: Record<string, number>; credits: number; month: number; stops: { this_month: number; last_month: number }; names: string[] }>(
    { stores: [], counts: {}, credits: 0, month: 0, stops: { this_month: 0, last_month: 0 }, names: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [domain, setDomain] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const res = await listCompetitorStores(token, { status });
      setData({ stores: res.stores, counts: res.counts, credits: res.credits_30d, month: res.credits_this_month, stops: res.budget_stops, names: res.competitor_names });
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load the stores.");
    } finally {
      setLoading(false);
    }
  }, [token, status]);

  useEffect(() => { if (ready) void load(); }, [ready, load]);

  const save = async (store: CompetitorStore, body: StoreUpdate) => {
    if (!token) return;
    setBusy(store.id);
    try {
      await updateCompetitorStore(token, store.id, body);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update the store.");
    } finally {
      setBusy(null);
    }
  };

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!token || !domain.trim()) return;
    setBusy("add");
    setNotice(null);
    try {
      const added = await addCompetitorStore(token, { domain: domain.trim() });
      setNotice(`${added.domain} is read from the next daily run (the product scraper reads the list exported at 02:05 UTC), if stores are on.`);
      setDomain("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not add the store.");
    } finally {
      setBusy(null);
    }
  };

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Store className="h-3.5 w-3.5" /> STORES</div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white">Competitor stores we read</h1>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            Each approved store&apos;s public catalogue is read about once a week by our product scraper: prices, discounts and stock, and a
            “New at” signal for a product it did not have before. Competitor domains your clients enter wait here for review. Only public
            pages are read, robots.txt is respected, and a store that blocks us three times is dropped until you unblock it. The scraper&apos;s
            own reads are free; Firecrawl credits are spent only on a page that blocked us (1 a page, 5 with the anti-bot proxy), a store
            without a sitemap (1 for its map) and AI extraction (5 a page).
          </p>
          <p className="mt-2 text-xs text-white/60">Firecrawl credits used in the last 30 days: <span className="font-mono text-white">{count(data.credits)}</span>
            {" "}· this month: <span className="font-mono text-white">{count(data.month)}</span>
            {data.counts.blocked ? <> · <span className="text-rose-300">{data.counts.blocked} approved store(s) dropped</span></> : null}</p>
          <p className="mt-1 text-xs text-white/50">
            Days the month credit budget stopped Firecrawl: this month <span className="font-mono text-white">{data.stops.this_month}</span>, last month{" "}
            <span className="font-mono text-white">{data.stops.last_month}</span>.
            {data.stops.this_month > 0 && data.stops.last_month > 0 ? <span className="text-amber-300"> Two months in a row: time to weigh a bigger Firecrawl plan, after reading big stores less often.</span> : null}
          </p>
        </div>

        <GlassCard className="p-5">
          <form onSubmit={add} className="flex flex-wrap items-end gap-3 text-sm">
            <label className="min-w-[260px] flex-1 space-y-1">
              <span className="block text-xs text-white/50">Store address or domain</span>
              <input aria-label="New store domain" value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="https://www.allbirds.com or allbirds.com" className="w-full rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-white placeholder:text-white/25" />
            </label>
            <button type="submit" disabled={busy === "add" || !domain.trim()} className="inline-flex items-center gap-1.5 rounded-lg bg-teal-500 px-4 py-2 font-medium text-[#071016] disabled:opacity-50">
              {busy === "add" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} Add store
            </button>
          </form>
          {notice && <p className="mt-3 text-xs text-teal-300">{notice}</p>}
          {data.names.length > 0 && (
            <p className="mt-3 text-xs leading-5 text-white/45">Competitors clients named without a web address (look up the store and add it): {data.names.join(", ")}</p>
          )}
        </GlassCard>

        <div className="flex flex-wrap items-center gap-2">
          {STATUSES.map((s) => (
            <button key={s.value} type="button" aria-pressed={status === s.value} onClick={() => setStatus(s.value)} className={`rounded-full border px-3 py-1.5 text-xs ${status === s.value ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/10 text-white/55 hover:text-white"}`}>
              {s.label} ({data.counts[s.value] ?? 0})
            </button>
          ))}
        </div>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
        <GlassCard className="overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="text-[11px] uppercase tracking-wider text-white/40">
              <tr><th className="px-4 py-3">Store</th><th className="px-4 py-3">Products</th><th className="px-4 py-3">Credits (30 days)</th><th className="px-4 py-3">Last read</th><th className="px-4 py-3">Health</th><th className="px-4 py-3" /></tr>
            </thead>
            <tbody>
              {loading ? (
                <tr><td colSpan={6} className="px-4 py-6 text-white/45"><Loader2 className="inline h-4 w-4 animate-spin" /> Loading…</td></tr>
              ) : data.stores.length === 0 ? (
                <tr><td colSpan={6} className="px-4 py-6 text-white/45">No stores here.</td></tr>
              ) : data.stores.map((s) => {
                const h = health(s);
                return (
                  <tr key={s.id} className="border-t border-white/[0.06] align-top">
                    <td className="px-4 py-3">
                      <a href={`https://${s.domain}`} target="_blank" rel="noopener noreferrer" className="font-medium text-white hover:text-teal-200">{s.domain} <ExternalLink className="inline h-3 w-3" /></a>
                      <div className="text-[11px] text-white/40">{KIND[s.kind]} · {s.source === "admin" ? "added by an admin" : s.source === "auto" ? "approved automatically: a Shopify store selling in Google Shopping results" : "a client's competitor"}{s.allow_stealth ? " · anti-bot proxy allowed" : ""}{s.use_llm ? " · AI extraction" : ""}</div>
                      {s.status === "approved" && <StoreSettings store={s} busy={busy === s.id} save={(body) => save(s, body)} />}
                    </td>
                    <td className="px-4 py-3 font-mono text-white/80">{s.product_count == null ? "—" : count(s.product_count)}</td>
                    <td className="px-4 py-3 font-mono text-white/80">{count(s.credits_30d)}</td>
                    <td className="px-4 py-3 text-xs text-white/45">{day(s.last_crawled_at) ?? "not yet"}</td>
                    <td className={`max-w-[260px] px-4 py-3 text-xs ${h.tone}`}>{h.text}</td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex flex-wrap justify-end gap-2">
                        {s.status !== "approved" && <button type="button" disabled={busy === s.id} onClick={() => void save(s, { status: "approved" })} aria-label={`Approve ${s.domain}`} className="inline-flex items-center gap-1 rounded-md border border-teal-400/30 px-2 py-1 text-xs text-teal-200 disabled:opacity-40"><Check className="h-3.5 w-3.5" /> Approve</button>}
                        {s.status !== "rejected" && <button type="button" disabled={busy === s.id} onClick={() => void save(s, { status: "rejected" })} aria-label={`Reject ${s.domain}`} className="inline-flex items-center gap-1 rounded-md border border-white/10 px-2 py-1 text-xs text-white/55 disabled:opacity-40"><X className="h-3.5 w-3.5" /> Reject</button>}
                        {s.blocked_at && <button type="button" disabled={busy === s.id} onClick={() => void save(s, { unblock: true })} aria-label={`Unblock ${s.domain}`} className="inline-flex items-center gap-1 rounded-md border border-amber-400/30 px-2 py-1 text-xs text-amber-200 disabled:opacity-40"><RotateCcw className="h-3.5 w-3.5" /> Unblock</button>}
                        {s.status === "approved" && (
                          <button type="button" disabled={busy === s.id} onClick={() => void save(s, { use_llm: !s.use_llm })} aria-label={`${s.use_llm ? "Stop" : "Use"} AI extraction for ${s.domain}`} title="For a store whose pages carry no structured price: Firecrawl's AI reads each page (5 credits a page, capped per day)" className="rounded-md border border-white/10 px-2 py-1 text-xs text-white/55 disabled:opacity-40">
                            {s.use_llm ? "Stop AI extraction" : "Use AI extraction"}
                          </button>
                        )}
                        {s.status === "approved" && (
                          <button type="button" disabled={busy === s.id} onClick={() => void save(s, { allow_stealth: !s.allow_stealth })} aria-label={`${s.allow_stealth ? "Stop" : "Allow"} the anti-bot proxy for ${s.domain}`} title="Firecrawl's dearer proxy for a store that blocks ordinary reads" className="rounded-md border border-white/10 px-2 py-1 text-xs text-white/55 disabled:opacity-40">
                            {s.allow_stealth ? "Stop anti-bot proxy" : "Allow anti-bot proxy"}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </GlassCard>
      </div>
    </AppShell>
  );
}
