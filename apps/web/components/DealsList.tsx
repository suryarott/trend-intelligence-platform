"use client";

import React, { useEffect, useState } from "react";
import { ExternalLink } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ProductImage } from "@/components/ProductImage";
import { ApiError, Deal, Deals, getDeals, OutsideDeal, ProductDeals } from "@/lib/api";
import { formatCurrency } from "@/lib/utils";

const SOURCE: Record<Deal["source"], string> = { google_shopping: "Google Shopping", amazon: "Amazon", best_sellers: "Best Sellers" };

/** What the deal is, in one line (the price cell's tooltip): "$33.99, was $40.00 (15% off)", "$36.00 → $27.00 with “…” (25% off)". */
export function dealLine(deal: Deal): string {
  const off = deal.pct != null ? ` (${deal.pct}% off)` : "";
  if (deal.kind === "marked_down") return `${formatCurrency(deal.price, deal.currency)}, was ${formatCurrency(deal.was_price ?? deal.price, deal.currency)}${off}`;
  if (deal.kind === "price_cut") return `${formatCurrency(deal.price, deal.currency)}, down from ${formatCurrency(deal.was_price ?? deal.price, deal.currency)} at the last check${off}`;
  if (deal.deal_price != null && deal.deal_price < deal.price) return `${formatCurrency(deal.price, deal.currency)} → ${formatCurrency(deal.deal_price, deal.currency)} with “${deal.label}”${off}`;
  return `${formatCurrency(deal.price, deal.currency)} · “${deal.label}”${deal.deal_price != null ? off : ""}`; // a saving already in the price, or a Prime price
}

/** The price a buyer pays with the deal, and the price it is down from (when known). */
export function prices(deal: Deal): { now: number; before: number | null } {
  if (deal.kind === "marked_down" || deal.kind === "price_cut") return { now: deal.price, before: deal.was_price };
  if (deal.deal_price != null && deal.deal_price < deal.price) return { now: deal.deal_price, before: deal.price };
  return { now: deal.price, before: null };
}

/** Whether the deal undercuts the client: cheaper than their price, in the same currency. */
export function belowYou(deal: Deal, ownPrice: number | null, currency: string | null): boolean {
  return ownPrice != null && (!currency || !deal.currency || deal.currency === currency) && prices(deal).now < ownPrice;
}

/** Deals below the client's price first, cheapest first; then the rest, deepest first. */
export function ordered(product: ProductDeals, currency: string | null): Deal[] {
  const below = product.deals.filter((d) => belowYou(d, product.own_price, currency)).sort((a, b) => prices(a).now - prices(b).now);
  const rest = product.deals.filter((d) => !belowYou(d, product.own_price, currency)).sort((a, b) => (b.pct ?? 0) - (a.pct ?? 0));
  return [...below, ...rest];
}

function Off({ pct, strong }: { pct: number | null; strong: boolean }) {
  if (pct == null) return <span className="text-white/30">—</span>;
  return <span className={`inline-block rounded-md px-1.5 py-0.5 font-mono text-[11px] font-semibold ${strong ? "bg-rose-500/20 text-rose-200" : "bg-white/[0.06] text-white/70"}`}>-{Math.round(pct)}%</span>;
}

function Price({ deal }: { deal: Deal }) {
  const { now, before } = prices(deal);
  return (
    <div title={dealLine(deal)} className="whitespace-nowrap">
      <span className="font-mono text-xs font-semibold text-white">{formatCurrency(now, deal.currency)}</span>
      {before != null && <s className="ml-1.5 font-mono text-[11px] text-white/35">{formatCurrency(before, deal.currency)}</s>}
      {deal.label && <div className="max-w-[12rem] truncate text-[10px] text-white/40" title={deal.label}>{deal.label}</div>}
    </div>
  );
}

function Title({ deal, sub }: { deal: Deal; sub: React.ReactNode }) {
  return (
    <div className="flex min-w-0 items-center gap-3">
      <ProductImage src={deal.image_url} category={null} alt="" contain className="h-10 w-10 shrink-0 rounded-md" iconClassName="h-4 w-4" />
      <div className="min-w-0">
      {deal.url ? (
        <a href={deal.url} target="_blank" rel="noopener noreferrer" title={deal.title ?? undefined} className="line-clamp-1 text-xs text-white/90 hover:text-teal-200">{deal.title} <ExternalLink className="inline h-3 w-3" /></a>
      ) : (
        <p className="line-clamp-1 text-xs text-white/90" title={deal.title ?? undefined}>{deal.title}</p>
      )}
      <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10px] text-white/40">{sub}</div>
      </div>
    </div>
  );
}

const TH = "px-3 py-2 text-left text-[10px] font-medium uppercase tracking-wider text-white/40";
const TD = "px-3 py-2.5 align-top";

function ProductTable({ product, currency }: { product: ProductDeals; currency: string | null }) {
  const rows = ordered(product, currency);
  const under = rows.filter((d) => belowYou(d, product.own_price, currency)).length;
  return (
    <GlassCard className="p-0">
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-4">
        <h3 className="min-w-0 truncate text-sm font-semibold text-white" title={product.name}>{product.name}</h3>
        <div className="flex items-center gap-2 text-[11px]">
          {product.own_price != null && (
            <span className={`rounded-full px-2 py-0.5 ${under ? "bg-rose-500/15 text-rose-200" : "bg-white/[0.06] text-white/50"}`}>
              {under ? `${under} deal${under === 1 ? "" : "s"} below your price` : "No deal below your price"}
            </span>
          )}
          <span className="text-white/45">{product.own_price != null ? `Your price ${formatCurrency(product.own_price, currency)}` : "No price of yours"}</span>
        </div>
      </div>
      <p className="mx-5 mt-3 rounded-lg border border-teal-400/20 bg-teal-400/[0.06] px-3 py-2 text-xs leading-5 text-teal-100">{product.action}</p>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[640px] border-t border-white/[0.06]">
          <thead>
            <tr><th className={TH}>Source</th><th className={TH}>Competitor</th><th className={TH}>Price</th><th className={TH}>Off</th><th className={TH}><span className="sr-only">Versus your price</span></th></tr>
          </thead>
          <tbody>
            {rows.map((deal, i) => {
              const below = belowYou(deal, product.own_price, currency);
              return (
                <tr key={`${deal.url ?? deal.title}-${i}`} data-below={below} className={`border-t border-white/[0.04] ${below ? "bg-rose-500/[0.04]" : product.own_price != null ? "opacity-60" : ""}`}>
                  <td className={`${TD} whitespace-nowrap text-[11px] text-white/60`}>{SOURCE[deal.source]}</td>
                  <td className={`${TD} max-w-0 w-full`}>
                    <Title deal={deal} sub={<>
                      <span>{deal.seller ?? "Amazon listing"}</span><span>·</span><span>seen {deal.seen_on}</span>
                      {deal.lasting && <span className="rounded-full border border-amber-400/30 px-1.5 text-amber-200">two checks in a row</span>}
                    </>} />
                  </td>
                  <td className={TD}><Price deal={deal} /></td>
                  <td className={TD}><Off pct={deal.pct} strong={below} /></td>
                  <td className={`${TD} whitespace-nowrap`}>{below && <span className="rounded-full bg-rose-500/20 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-rose-200">Below you</span>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </GlassCard>
  );
}

export const OTHER = "Other";

/** The categories of the outside deals with how many each has, in the order the deals are ranked (so the strongest category first). */
export function categoriesOf(deals: OutsideDeal[]): { name: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const d of deals) counts.set(d.category ?? OTHER, (counts.get(d.category ?? OTHER) ?? 0) + 1);
  return [...counts].map(([name, count]) => ({ name, count }));
}

function Chip({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={active} onClick={onClick} className={`rounded-full border px-3 py-1 text-xs ${active ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/10 text-white/55 hover:text-white"}`}>
      {label}
    </button>
  );
}

function DealCard({ deal }: { deal: OutsideDeal }) {
  const { now, before } = prices(deal);
  return (
    <GlassCard className="flex flex-col overflow-hidden p-0" data-deal={deal.asin}>
      <div className="relative bg-white">
        <ProductImage src={deal.image_url} category={null} alt="" contain className="h-40 w-full" iconClassName="h-8 w-8" />
        {deal.pct != null && <span className="absolute left-2 top-2 rounded-md bg-rose-600 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-white">-{Math.round(deal.pct)}%</span>}
      </div>
      <div className="flex flex-1 flex-col gap-2 p-3">
        {deal.url ? (
          <a href={deal.url} target="_blank" rel="noopener noreferrer" title={deal.title ?? undefined} className="line-clamp-2 text-xs text-white/90 hover:text-teal-200">{deal.title} <ExternalLink className="inline h-3 w-3" /></a>
        ) : (
          <p className="line-clamp-2 text-xs text-white/90" title={deal.title ?? undefined}>{deal.title}</p>
        )}
        <div title={dealLine(deal)}>
          <span className="font-mono text-sm font-semibold text-white">{formatCurrency(now, deal.currency)}</span>
          {before != null && <s className="ml-1.5 font-mono text-[11px] text-white/35">{formatCurrency(before, deal.currency)}</s>}
          {deal.label && <div className="truncate text-[10px] text-white/40" title={deal.label}>{deal.label}</div>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          {deal.rising && <span className="rounded-full bg-emerald-500/15 px-1.5 text-[10px] text-emerald-200">rising</span>}
          <span className="text-teal-100">{deal.demand}</span>
        </div>
        <div className="mt-auto flex flex-wrap gap-1.5 text-[10px] text-white/40">
          <span>{SOURCE[deal.source]}</span><span>·</span><span>{deal.where}</span><span>·</span><span>seen {deal.seen_on}</span>
        </div>
      </div>
    </GlassCard>
  );
}

function Outside({ data }: { data: Deals }) {
  const [category, setCategory] = useState<string | null>(null); // null: every category
  const categories = categoriesOf(data.outside);
  const shown = category == null ? data.outside : data.outside.filter((d) => (d.category ?? OTHER) === category);
  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-lg font-bold text-white">Deals driving demand outside your catalog</h2>
        <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
          Products you don&apos;t sell that are on a deal and selling: a deal in the Amazon results for one of your market ideas where more people are buying (or 1,000+ a
          month, or a best-seller badge), and products on a deal that are climbing the Best Sellers charts of your industries.
          {` Checked: ${data.ideas_checked} market idea${data.ideas_checked === 1 ? "" : "s"}, ${data.charts_checked} chart${data.charts_checked === 1 ? "" : "s"}.`}
        </p>
      </div>
      {data.outside.length === 0 ? (
        <GlassCard className="p-6 text-sm text-white/55">
          {data.ideas_checked || data.charts_checked
            ? "No deals with demand behind them right now. This list changes with the weekly Amazon searches and Best Sellers charts."
            : "Nothing to check yet: add market ideas on Product Opportunities and choose your industries in your organization settings."}
        </GlassCard>
      ) : (
        <>
          {categories.length > 1 && (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Category">
              <Chip label={`All (${data.outside.length})`} active={category == null} onClick={() => setCategory(null)} />
              {categories.map((c) => <Chip key={c.name} label={`${c.name} (${c.count})`} active={category === c.name} onClick={() => setCategory(c.name)} />)}
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {shown.map((deal) => <DealCard key={deal.asin} deal={deal} />)}
          </div>
        </>
      )}
    </section>
  );
}

export function DealsList({ token }: { token: string }) {
  const [data, setData] = useState<Deals | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getDeals(token).then(setData).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the deals."));
  }, [token]);

  return (
    <div className="space-y-10">
      <section className="space-y-4">
        <div>
          <h2 className="text-lg font-bold text-white">Discounts on your products</h2>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            Competitor offers on a deal: markdowns and price cuts in the weekly Google Shopping prices of the products you follow, and coupons, savings and price cuts in the
            Amazon results for your products&apos; search phrases. Deals below your price come first.
            {data && ` Checked: ${data.followed} followed product${data.followed === 1 ? "" : "s"} on Google Shopping, ${data.amazon_checked} on Amazon.`}
          </p>
        </div>
        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
        {!data && !error && <GlassCard className="h-40 animate-pulse p-6"><span /></GlassCard>}
        {data && data.products.length === 0 && (
          <GlassCard className="p-6 text-sm text-white/55">
            {data.followed || data.amazon_checked
              ? "No competitor deals right now. New markdowns show up here after the next weekly price check."
              : "Nothing to check yet: follow your products on the Pricing screen, and their Amazon results arrive with the weekly Amazon searches."}
          </GlassCard>
        )}
        {data && data.products.length > 0 && (
          <div className="space-y-4">
            {data.products.map((product) => <ProductTable key={product.product_id} product={product} currency={data.currency} />)}
          </div>
        )}
      </section>
      {data && <Outside data={data} />}
    </div>
  );
}
