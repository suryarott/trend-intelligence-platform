"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Compass, Loader2, Plus, X } from "lucide-react";
import { CategoryTrending } from "@/components/CategoryTrending";
import { GlassCard } from "@/components/GlassCard";
import { MetaAdsNote, UpsideList } from "@/components/UpsideList";
import { addDiscoveryCategory, ApiError, DiscoveryCategories, DiscoveryCategory, getDiscoveryCategories, removeDiscoveryCategory } from "@/lib/api";
import { MARKET } from "@/lib/market";

const EDITOR_ROLES = ["client_admin", "client_manager"];
// Where a chosen category is searched, per market (apps/api/app/market_discovery.py; the product scraper's crawler/sites.csv).
const WHERE: Record<string, string> = {
  US: "Amazon US, Walmart, eBay, Etsy and Wayfair",
  IN: "Amazon India, Flipkart, Ajio, Nykaa and Croma",
};
const EXAMPLES: Record<string, string> = { US: "air fryer", IN: "cotton saree" };

/** How far along a category's collection is, in words. */
export function categoryStatus(c: DiscoveryCategory): string {
  return c.first_searched_on ? `searched since ${c.first_searched_on}` : "waiting for the next collection, usually within a day";
}

/** Market discovery: the categories the client chose to explore beyond its catalogue, and the products with upside found under them. */
export function MarketDiscovery({ token, role }: { token: string; role: string }) {
  const [data, setData] = useState<DiscoveryCategories | null>(null);
  const [phrase, setPhrase] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canEdit = EDITOR_ROLES.includes(role);

  const load = useCallback(() => {
    getDiscoveryCategories(token).then((value) => { setData(value); setError(null); })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load your categories."));
  }, [token]);
  useEffect(() => { load(); }, [load]);

  const addPhrase = async (value: string) => {
    setBusy(true);
    setError(null);
    try {
      await addDiscoveryCategory(token, value);
      setPhrase("");
      load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not add the category.");
    } finally {
      setBusy(false);
    }
  };

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (phrase.trim()) await addPhrase(phrase);
  };

  const remove = async (category: DiscoveryCategory) => {
    setBusy(true);
    setError(null);
    try {
      await removeDiscoveryCategory(token, category.id);
      if (selected === category.phrase) setSelected(null);
      load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not remove the category.");
    } finally {
      setBusy(false);
    }
  };

  const categories = data?.categories ?? [];
  const phrases = selected ? [selected] : categories.map((c) => c.phrase);
  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-bold text-white"><Compass className="h-4 w-4 text-teal-300" />Explore a category you don’t sell yet</h2>
          <p className="mt-1 text-sm text-white/45">Add a product category and we search it on {WHERE[MARKET.code] ?? MARKET.amazon} with the rest of your market. What sells there shows below with its upside score. Up to {data?.limit ?? 10} categories.</p>
        </div>
        {canEdit && (
          <form onSubmit={add} className="flex flex-wrap gap-2">
            <label htmlFor="discovery-category" className="sr-only">Product category</label>
            <input id="discovery-category" value={phrase} onChange={(e) => setPhrase(e.target.value)} maxLength={60} placeholder={`A product category, for example “${EXAMPLES[MARKET.code] ?? "air fryer"}”`}
              className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-sm text-white placeholder:text-white/30" />
            <button type="submit" disabled={busy || !phrase.trim() || categories.length >= (data?.limit ?? 10)} className="inline-flex items-center gap-1.5 rounded-lg border border-teal-400/30 bg-teal-400/10 px-3 py-2 text-xs text-teal-100 disabled:opacity-50">
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />} Add category
            </button>
          </form>
        )}
        {error && <GlassCard className="p-3 text-sm text-rose-300">{error}</GlassCard>}
        {categories.length > 0 ? (
          <ul className="flex flex-wrap gap-2" aria-label="Your categories">
            {categories.map((c) => (
              <li key={c.id} className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs ${selected === c.phrase ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/[0.08] bg-white/[0.03] text-white/70"}`}>
                <button type="button" aria-pressed={selected === c.phrase} onClick={() => setSelected(selected === c.phrase ? null : c.phrase)} title={categoryStatus(c)}>
                  {c.phrase} <span className="text-white/35">· {c.first_searched_on ? "searched" : "waiting"}</span>
                </button>
                {canEdit && <button type="button" aria-label={`Remove ${c.phrase}`} disabled={busy} onClick={() => void remove(c)} className="text-white/40 hover:text-rose-300"><X className="h-3 w-3" /></button>}
              </li>
            ))}
          </ul>
        ) : data && <p className="text-xs text-white/40">{canEdit ? "No categories yet: add one above." : "No categories yet: an admin or manager on your team can add them."}</p>}
        {selected && <MetaAdsNote ads={categories.find((c) => c.phrase === selected)?.meta_ads} />}
      </section>
      {categories.length > 0 && (
        <UpsideList key={phrases.join("|")} token={token} phrases={phrases} title={selected ? `What sells under “${selected}”` : "What sells in the categories you explore"}
          emptyText="Nothing found yet. Products appear here once the first searches of your categories have been collected, usually within a day." />
      )}
      <CategoryTrending token={token} onExplore={canEdit ? addPhrase : undefined} />
    </div>
  );
}
