"use client";

import React from "react";
import { GlassCard } from "@/components/GlassCard";
import type { Discovery, RisingSearch } from "@/lib/api";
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
        Nothing rising yet under your {plural(data.tracked, "product phrase")}. Google is asked for each phrase in turn,
        so new products can take a day or two to show up.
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
          <ul className="mt-2 divide-y divide-white/[0.06]">
            {d.searches.map((s) => (
              <Row key={s.query} s={s} />
            ))}
          </ul>
        </GlassCard>
      ))}
      {waiting > 0 && (
        <p className="text-xs text-white/40">
          {plural(waiting, "phrase")} with nothing rising in the last 14 days (or not asked yet).
        </p>
      )}
    </div>
  );
}
