"use client";

import React, { useEffect, useState } from "react";
import { Loader2, Plus, Search, TrendingUp } from "lucide-react";
import { CategoryMarket } from "@/components/CategoryMarket";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, CategoryTrending as Trending, ChartCategory, getCategoryTrending, getChartCategories, TrendingItem } from "@/lib/api";
import { MARKET } from "@/lib/market";
import { count, formatCurrency } from "@/lib/utils";

export type SortKey = "rank" | "climb" | "reviews" | "bought";
const SORTS: { key: SortKey; label: string }[] = [
  { key: "rank", label: "Chart rank" },
  { key: "climb", label: "Fastest climbing" },
  { key: "reviews", label: "Most reviews a day" },
  { key: "bought", label: "Most bought last month" },
];

/** The departments whose name contains every word typed, in their own order. */
export function filterCategories(categories: ChartCategory[], query: string): ChartCategory[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return categories.filter((c) => words.every((w) => c.label.toLowerCase().includes(w)));
}

/** The chart sorted by `by`; products without the figure go last, in chart order. New entries count as the fastest climbers. */
export function sortItems(items: TrendingItem[], by: SortKey): TrendingItem[] {
  if (by === "rank") return [...items].sort((a, b) => a.rank - b.rank);
  const value = (i: TrendingItem) =>
    by === "climb" ? (i.new_on_chart ? Infinity : i.places_per_week) : by === "reviews" ? i.reviews_per_day : i.bought_past_month;
  return [...items].sort((a, b) => (value(b) ?? -Infinity) - (value(a) ?? -Infinity) || a.rank - b.rank);
}

/** How fast the product moves, in words: "new on the chart · +12 places a week · +8 reviews a day · 2,000+ bought last month". */
export function velocityText(item: TrendingItem): string {
  const bits: string[] = [];
  if (item.new_on_chart) bits.push("new on the chart");
  else if (item.places_per_week != null && item.places_per_week !== 0) bits.push(`${item.places_per_week > 0 ? "+" : ""}${item.places_per_week} places a week`);
  else if (item.places_per_week === 0) bits.push("same place");
  if (item.reviews_per_day != null && item.reviews_per_day > 0) bits.push(`+${item.reviews_per_day} reviews a day`);
  if (item.bought_past_month != null) bits.push(`${count(item.bought_past_month)}+ bought last month`);
  return bits.join(" · ");
}

/** What the product's own page adds, in words: "Best Sellers Rank #40 in Kitchen & Dining (+60 in a week) · MRP $129.99 · sold by Amazon.com". */
export function pageText(item: TrendingItem): string {
  const bits: string[] = [];
  if (item.bsr != null) {
    const moved = item.bsr_change ? ` (${item.bsr_change > 0 ? "+" : ""}${count(item.bsr_change)} in a week)` : "";
    bits.push(`Best Sellers Rank #${count(item.bsr)}${item.bsr_category ? ` in ${item.bsr_category}` : ""}${moved}`);
  }
  if (item.mrp != null && (item.price == null || item.mrp > item.price)) bits.push(`MRP ${formatCurrency(item.mrp, item.currency)}`);
  if (item.seller) bits.push(`sold by ${item.seller}`);
  return bits.join(" · ");
}

function ItemRow({ item }: { item: TrendingItem }) {
  const velocity = velocityText(item);
  const page = pageText(item);
  return (
    <li className="flex items-start gap-3 py-2">
      <span className="w-8 shrink-0 text-right text-sm font-semibold text-white/60">#{item.rank}</span>
      <div className="min-w-0 flex-1">
        <a href={item.url} target="_blank" rel="noopener noreferrer" className="line-clamp-2 text-sm text-white hover:text-teal-200">{item.title}</a>
        <p className="mt-0.5 text-xs text-white/45">
          {formatCurrency(item.price, item.currency)}
          {item.rating != null && ` · ${item.rating}★`}
          {item.reviews != null && ` · ${count(item.reviews)} ratings`}
        </p>
        {velocity && <p className={`mt-0.5 text-xs ${item.new_on_chart || (item.places_per_week ?? 0) > 0 ? "text-teal-300" : "text-white/55"}`}>{velocity}</p>}
        {page && <p className="mt-0.5 text-xs text-white/45">{page}</p>}
      </div>
    </li>
  );
}

/** Trending by category: pick or search an Amazon department of this market, see its Best Sellers with how fast each product moves, and its
 * New Releases. `onExplore` (editors only) adds the department as a discovery category, so the collectors search it on every marketplace. */
export function CategoryTrending({ token, onExplore }: { token: string; onExplore?: (phrase: string) => Promise<void> }) {
  const [categories, setCategories] = useState<ChartCategory[] | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [trending, setTrending] = useState<Trending | null>(null);
  const [sort, setSort] = useState<SortKey>("rank");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getChartCategories(token).then(setCategories).catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the categories."));
  }, [token]);

  const chosen = categories?.find((c) => c.path === selected) ?? null;
  const hasCharts = Boolean(chosen && (chosen.has_best_sellers || chosen.has_new_releases));

  useEffect(() => {
    if (!selected || !hasCharts) { setTrending(null); return; }
    let live = true;
    setLoading(true);
    setError(null);
    getCategoryTrending(token, selected)
      .then((value) => { if (live) setTrending(value); })
      .catch((err) => { if (live) { setTrending(null); setError(err instanceof ApiError ? err.message : "Could not load this category."); } })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [token, selected, hasCharts]);

  const shown = filterCategories(categories ?? [], query);
  return (
    <section className="space-y-3">
      <div>
        <h2 className="flex items-center gap-2 text-lg font-bold text-white"><TrendingUp className="h-4 w-4 text-teal-300" />Trending by category</h2>
        <p className="mt-1 text-sm text-white/45">What climbs the {MARKET.amazon} Best Sellers chart of a department, how fast each product moves, and what is new, then each marketplace&apos;s best sellers side by side with a market analysis. Movement is measured against the reading a week earlier; no site shows sales numbers.</p>
      </div>
      <div className="relative">
        <label htmlFor="chart-category-search" className="sr-only">Search categories</label>
        <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-white/30" />
        <input id="chart-category-search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search categories, for example “kitchen”"
          className="w-full rounded-lg border border-white/10 bg-black/30 py-2 pl-9 pr-3 text-sm text-white placeholder:text-white/30" />
      </div>
      {categories && categories.length === 0 && <p className="text-xs text-white/40">No category charts have been read in your market yet.</p>}
      {categories && categories.length > 0 && shown.length === 0 && <p className="text-xs text-white/40">No category matches “{query}”.</p>}
      {shown.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label="Categories">
          {shown.map((c) => (
            <li key={c.path}>
              <button type="button" aria-pressed={selected === c.path} onClick={() => setSelected(c.path)}
                className={`rounded-full border px-3 py-1.5 text-xs ${selected === c.path ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/[0.08] bg-white/[0.03] text-white/70"}`}>
                {c.label}
              </button>
            </li>
          ))}
        </ul>
      )}
      {error && <GlassCard className="p-3 text-sm text-rose-300">{error}</GlassCard>}
      {loading && <p className="flex items-center gap-2 text-xs text-white/45"><Loader2 className="h-3.5 w-3.5 animate-spin" />Loading…</p>}
      {trending && !loading && (
        <GlassCard className="space-y-4 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-semibold text-white">{trending.label}</h3>
            {onExplore && (
              <button type="button" onClick={() => void onExplore(trending.label)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-teal-400/30 bg-teal-400/10 px-3 py-1.5 text-xs text-teal-100">
                <Plus className="h-3.5 w-3.5" />Explore this category
              </button>
            )}
          </div>
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-white/45">
                Best Sellers{trending.captured_on ? ` of ${trending.captured_on}` : ""}
                {trending.captured_on && (trending.previous_on ? `, compared with ${trending.previous_on}` : ". Movement shows once there is a reading a week older.")}
              </p>
              <div className="flex gap-1" role="group" aria-label="Sort by">
                {SORTS.map((s) => (
                  <button key={s.key} type="button" aria-pressed={sort === s.key} onClick={() => setSort(s.key)}
                    className={`rounded-md px-2 py-1 text-xs ${sort === s.key ? "bg-white/10 text-white" : "text-white/45"}`}>{s.label}</button>
                ))}
              </div>
            </div>
            {trending.best_sellers.length > 0
              ? <ul className="divide-y divide-white/[0.06]" aria-label="Best Sellers">{sortItems(trending.best_sellers, sort).map((i) => <ItemRow key={i.asin} item={i} />)}</ul>
              : <p className="mt-2 text-xs text-white/40">No Best Sellers reading for this category yet.</p>}
          </div>
          {trending.new_releases.length > 0 && (
            <div>
              <p className="text-xs text-white/45">New Releases of {trending.new_releases_on}{trending.new_releases_previous_on ? `, compared with ${trending.new_releases_previous_on}` : ""}</p>
              <ul className="divide-y divide-white/[0.06]" aria-label="New Releases">{trending.new_releases.map((i) => <ItemRow key={i.asin} item={i} />)}</ul>
            </div>
          )}
        </GlassCard>
      )}
      {chosen && !loading && <CategoryMarket token={token} path={chosen.path} Row={ItemRow} />}
    </section>
  );
}
