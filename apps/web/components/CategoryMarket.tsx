"use client";

import React, { useEffect, useState } from "react";
import { BarChart3, Loader2 } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, CategoryMarket as Market, getCategoryMarket, SiteBestSellers, TrendingItem } from "@/lib/api";
import { count, formatCurrency } from "@/lib/utils";

/** The site's list in figures, one line each: price band, ratings, discounts, turnover. Missing figures are left out. */
export function siteFacts(site: SiteBestSellers): string[] {
  const facts: string[] = [];
  if (site.price_median != null) {
    const band = site.price_low != null && site.price_high != null && site.price_low !== site.price_high
      ? ` (half between ${formatCurrency(site.price_low, site.currency)} and ${formatCurrency(site.price_high, site.currency)})` : "";
    facts.push(`Median price ${formatCurrency(site.price_median, site.currency)}${band}`);
  }
  if (site.rating_median != null || site.ratings_median != null) {
    const bits = [site.rating_median != null ? `${site.rating_median}★` : null, site.ratings_median != null ? `${count(site.ratings_median)} ratings` : null];
    facts.push(`Median ${bits.filter(Boolean).join(" over ")}`);
  }
  if (site.discounted_share != null) {
    facts.push(site.discount_median_pct != null
      ? `${Math.round(site.discounted_share * 100)}% below MRP, by a median ${site.discount_median_pct}%`
      : "No discounts below MRP");
  }
  if (site.new_entrants != null) facts.push(`${site.new_entrants} new since ${site.previous_on}`);
  return facts;
}

/** Market analysis of one department: each marketplace's best-selling list in this market side by side, the findings across them, and
 * the chosen site's list with how fast each product moves. Amazon's is its Best Sellers chart; the others are the sites' own
 * best-selling order, read weekly. `Row` draws one product (Trending by category's row, so both lists read the same). */
export function CategoryMarket({ token, path, Row }: { token: string; path: string; Row: (props: { item: TrendingItem }) => React.ReactNode }) {
  const [market, setMarket] = useState<Market | null>(null);
  const [site, setSite] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setLoading(true);
    setError(null);
    getCategoryMarket(token, path)
      .then((value) => { if (live) { setMarket(value); setSite(value.sites.find((s) => s.marketplace !== "amazon")?.marketplace ?? value.sites[0]?.marketplace ?? null); } })
      .catch((err) => {
        if (!live) return;
        setMarket(null);
        setError(err instanceof ApiError && err.status === 404 ? null : err instanceof ApiError ? err.message : "Could not load the market analysis.");
      })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [token, path]);

  if (loading) return <p className="flex items-center gap-2 text-xs text-white/45"><Loader2 className="h-3.5 w-3.5 animate-spin" />Loading the market analysis…</p>;
  if (error) return <GlassCard className="p-3 text-sm text-rose-300">{error}</GlassCard>;
  if (!market || market.sites.length === 0) return null;
  const shown = market.sites.find((s) => s.marketplace === site) ?? market.sites[0];
  return (
    <GlassCard className="space-y-4 p-4" aria-label="Market analysis">
      <div>
        <h3 className="flex items-center gap-2 text-base font-semibold text-white"><BarChart3 className="h-4 w-4 text-teal-300" />Market analysis: {market.label}</h3>
        <p className="mt-1 text-xs text-white/45">Each marketplace&apos;s best sellers in this department. Amazon&apos;s is its Best Sellers chart; the other sites&apos; is their own best-selling order, read weekly. No site shows unit sales.</p>
      </div>
      {market.findings.length > 0 && (
        <ul className="list-disc space-y-1 pl-5 text-sm text-white/80" aria-label="Findings">
          {market.findings.map((f) => <li key={f}>{f}</li>)}
        </ul>
      )}
      <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3" aria-label="Marketplaces">
        {market.sites.map((s) => (
          <li key={s.marketplace}>
            <button type="button" aria-pressed={s.marketplace === shown.marketplace} onClick={() => setSite(s.marketplace)}
              className={`w-full rounded-lg border p-3 text-left ${s.marketplace === shown.marketplace ? "border-teal-300/40 bg-teal-400/10" : "border-white/[0.08] bg-white/[0.03]"}`}>
              <p className="text-sm font-semibold text-white">{s.name} <span className="font-normal text-white/45">· {s.products} products · {s.captured_on}</span></p>
              {siteFacts(s).map((fact) => <p key={fact} className="mt-0.5 text-xs text-white/55">{fact}</p>)}
            </button>
          </li>
        ))}
      </ul>
      <div>
        <p className="text-xs text-white/45">
          {shown.name} best sellers of {shown.captured_on}
          {shown.previous_on ? `, compared with ${shown.previous_on}` : ". Movement shows once there is a reading a week older."}
        </p>
        <ul className="divide-y divide-white/[0.06]" aria-label={`${shown.name} best sellers`}>
          {shown.items.map((i) => <Row key={i.asin} item={i} />)}
        </ul>
      </div>
    </GlassCard>
  );
}
