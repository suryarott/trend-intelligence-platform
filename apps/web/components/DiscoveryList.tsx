"use client";

import React from "react";
import { GlassCard } from "@/components/GlassCard";
import type { Buyers, Discovery, FastSeller, RisingSearch } from "@/lib/api";
import { cn, plural } from "@/lib/utils";

const BREAKOUT = 5000; // Google reports anything above this as "Breakout"

export function growthText(pct: number): string {
  return pct >= BREAKOUT ? "5,000%+" : `+${pct.toLocaleString("en-US")}%`;
}

function Row({ s }: { s: RisingSearch }) {
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2 text-sm">
      <div className="min-w-0">
        <span className="text-white">{s.query}</span>
        {s.new_words.length > 0 && (
          <span className="ml-2 text-xs text-teal-300/80">adds “{s.new_words.join(" ")}”</span>
        )}
        {!s.shares_words && (
          <span className="ml-2 rounded-lg bg-white/[0.06] px-2 py-0.5 text-[11px] text-white/60">usually a brand or store</span>
        )}
        {s.in_catalogue && (
          <span className="ml-2 rounded-lg bg-white/[0.06] px-2 py-0.5 text-[11px] text-white/60">your products under this phrase already say this</span>
        )}
      </div>
      <div className="flex items-baseline gap-3 font-mono text-xs text-white/50">
        <span className="text-teal-300">{growthText(s.growth_pct)}</span>
        <span>seen {plural(s.days_seen, "day")}</span>
      </div>
    </li>
  );
}

function Seller({ s }: { s: FastSeller }) {
  const sold = s.bought_past_month.toLocaleString("en-US");
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2 text-sm">
      <a href={s.url} target="_blank" rel="noopener noreferrer" className="min-w-0 text-white hover:text-teal-300">
        {s.title}
      </a>
      <div className="flex flex-wrap items-baseline gap-x-3 font-mono text-xs text-white/50">
        <span className="text-teal-300">
          {sold} bought last month
          {s.bought_before !== null && s.bought_before !== s.bought_past_month ? ` (${s.bought_before.toLocaleString("en-US")} a week ago)` : ""}
        </span>
        <span>{plural(s.reviews, "review")}</span>
        {s.price !== null && <span>${s.price.toFixed(2)}</span>}
      </div>
    </li>
  );
}

function BuyersBlock({ b, divided }: { b: Buyers; divided: boolean }) {
  const counted = b.positive_pct !== null && b.negative_pct !== null;
  return (
    <div className={cn(divided && "mt-4 border-t border-white/[0.08] pt-3")}>
      <h3 className="text-xs font-mono uppercase tracking-wider text-white/50">What buyers say about this kind of product, read {b.measured_on}</h3>
      <p className="mt-1 text-sm text-white">
        {b.reading}
        {counted && (
          <span className="ml-2 font-mono text-xs text-white/50">
            {b.positive_pct}% positive, {b.negative_pct}% negative, from {plural(b.reviews_read, "recent review")}
            {b.recent_stars !== null && `, averaging ${b.recent_stars.toFixed(1)} stars`}
          </span>
        )}
        {!counted && <span className="ml-2 font-mono text-xs text-white/50">{b.reviews_read} counted so far</span>}
      </p>
      {b.praise.length > 0 && <p className="mt-1 text-xs text-white/60">Liked: {b.praise.join(", ")}</p>}
      {b.complaints.length > 0 && <p className="mt-0.5 text-xs text-white/60">Complaints: {b.complaints.join(", ")}</p>}
      <p className="mt-1 text-[11px] text-white/40">
        From recent Amazon reviews of{" "}
        <a href={b.url} target="_blank" rel="noopener noreferrer" className="underline hover:text-teal-300">
          this phrase’s best-selling listing
        </a>
        , labelled by an AI and counted. It describes this kind of product, not yours.
      </p>
    </div>
  );
}

export function DiscoveryList({ data }: { data: Discovery }) {
  if (data.tracked === 0) {
    return (
      <GlassCard variant="subtle" className="p-6 text-sm text-white/50">
        Add products to your catalogue and the searches rising next to them appear here within a day.
      </GlassCard>
    );
  }
  if (data.phrases.length === 0) {
    return (
      <GlassCard variant="subtle" className="p-6 text-sm text-white/50">
        Nothing rising or selling fast yet under your {plural(data.tracked, "product phrase")}. Each phrase is looked up in
        turn, so new products can take a day or two to show up.
      </GlassCard>
    );
  }
  const waiting = data.tracked - data.phrases.length;
  return (
    <div className="space-y-4">
      {data.phrases.map((d) => (
        <GlassCard key={d.phrase} className="p-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-white">{d.phrase}</h2>
            <span className={cn("rounded-lg px-2 py-0.5 text-[11px]", d.kind === "product" ? "bg-teal-500/15 text-teal-200" : "bg-white/[0.06] text-white/50")}>
              {d.kind === "product" ? d.products.join(", ") : "market idea, not in your catalogue"}
            </span>
          </div>
          {d.amazon_rating !== null && (
            <p className="mt-1 text-xs text-white/50" title="Stars averaged over the Amazon listings read, weighted by each listing’s number of reviews">
              Amazon buyers rate this kind of product {d.amazon_rating.toFixed(1)} of 5
            </p>
          )}
          {d.searches.length > 0 && (
            <ul className="mt-2 divide-y divide-white/[0.06]">
              {d.searches.map((s) => (
                <Row key={s.query} s={s} />
              ))}
            </ul>
          )}
          {d.fast_sellers.length > 0 && (
            <div className={cn(d.searches.length > 0 && "mt-4 border-t border-white/[0.08] pt-3")}>
              <h3 className="text-xs font-mono uppercase tracking-wider text-white/50">
                Selling fast on Amazon US{d.amazon_checked ? `, read ${d.amazon_checked}` : ""}
              </h3>
              <ul className="mt-1 divide-y divide-white/[0.06]">
                {d.fast_sellers.map((s) => (
                  <Seller key={s.asin} s={s} />
                ))}
              </ul>
              <p className="mt-1 text-[11px] text-white/40">
                Amazon’s own rounded count of sales in the last month, for listings that sell at least as much as the typical one in this search,
                fewest reviews for their sales first. Few reviews usually means a newer listing, but reviews lag: a lead to check.
              </p>
            </div>
          )}
          {d.buyers && <BuyersBlock b={d.buyers} divided={d.searches.length > 0 || d.fast_sellers.length > 0} />}
        </GlassCard>
      ))}
      {waiting > 0 && (
        <p className="text-xs text-white/40">
          {plural(waiting, "phrase")} with nothing rising in the last 14 days or selling fast on Amazon (or not read yet).
        </p>
      )}
    </div>
  );
}
