"use client";

import React, { useEffect, useState } from "react";
import { ExternalLink } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, Deal, Deals, getDeals } from "@/lib/api";

const SYMBOL: Record<string, string> = { USD: "$", GBP: "£", EUR: "€", INR: "₹" };
const money = (value: number, currency: string | null) =>
  `${SYMBOL[currency ?? ""] ?? ""}${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${SYMBOL[currency ?? ""] ? "" : ` ${currency ?? ""}`.trimEnd()}`;
const SOURCE: Record<Deal["source"], string> = { google_shopping: "Google Shopping", amazon: "Amazon" };

/** What the deal is, in one line: "$33.99, was $40.00 (15% off)", "$36.00 → $27.00 with the coupon (25% off)", "Exclusive Prime price". */
export function dealLine(deal: Deal): string {
  const off = deal.pct != null ? ` (${deal.pct}% off)` : "";
  if (deal.kind === "marked_down") return `${money(deal.price, deal.currency)}, was ${money(deal.was_price ?? deal.price, deal.currency)}${off}`;
  if (deal.kind === "price_cut") return `${money(deal.price, deal.currency)}, down from ${money(deal.was_price ?? deal.price, deal.currency)} at the last check${off}`;
  if (deal.deal_price != null) return `${money(deal.price, deal.currency)} → ${money(deal.deal_price, deal.currency)} with “${deal.label}”${off}`;
  return `${money(deal.price, deal.currency)} · “${deal.label}”`;
}

export function DealsList({ token }: { token: string }) {
  const [data, setData] = useState<Deals | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getDeals(token).then(setData).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the deals."));
  }, [token]);

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-lg font-bold text-white">Discounts on your products</h2>
        <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
          Competitor offers on a deal: markdowns and price cuts in the weekly Google Shopping prices of the products you follow, and coupons, savings and price cuts in the
          Amazon results for your products&apos; search phrases.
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
        <div className="grid gap-4 lg:grid-cols-2">
          {data.products.map((product) => (
            <GlassCard key={product.product_id} className="flex flex-col gap-3 p-5">
              <div className="flex items-baseline justify-between gap-3">
                <h3 className="min-w-0 truncate text-sm font-semibold text-white" title={product.name}>{product.name}</h3>
                <span className="shrink-0 text-[11px] text-white/45">{product.own_price != null ? `Your price ${money(product.own_price, data.currency)}` : "No price of yours"}</span>
              </div>
              <p className="rounded-lg border border-teal-400/20 bg-teal-400/[0.06] px-3 py-2 text-xs leading-5 text-teal-100">{product.action}</p>
              <ul className="space-y-2.5 border-t border-white/[0.06] pt-3">
                {product.deals.map((deal, i) => (
                  <li key={`${deal.url ?? deal.title}-${i}`} className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="rounded-full border border-white/10 px-2 py-0.5 text-[10px] text-white/60">{SOURCE[deal.source]}</span>
                      {deal.lasting && <span className="rounded-full border border-amber-400/30 px-2 py-0.5 text-[10px] text-amber-200">two checks in a row</span>}
                      <span className="text-white/40">{deal.seller ?? "Amazon listing"} · seen {deal.seen_on}</span>
                    </div>
                    {deal.url ? (
                      <a href={deal.url} target="_blank" rel="noopener noreferrer" className="line-clamp-1 text-xs text-white/85 hover:text-teal-200">{deal.title} <ExternalLink className="inline h-3 w-3" /></a>
                    ) : (
                      <p className="line-clamp-1 text-xs text-white/85">{deal.title}</p>
                    )}
                    <p className="font-mono text-[11px] text-white/60">{dealLine(deal)}</p>
                  </li>
                ))}
              </ul>
            </GlassCard>
          ))}
        </div>
      )}
    </section>
  );
}
