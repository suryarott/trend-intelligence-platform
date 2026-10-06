"use client";

import React from "react";
import Link from "next/link";
import { TrendingDown, TrendingUp, Minus } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import type { ProductDemandTrend } from "@/lib/api";

const DIRECTION: Record<string, { label: string; variant: StatusVariant; Icon: typeof TrendingUp }> = {
  rising: { label: "Rising", variant: "emerald", Icon: TrendingUp },
  falling: { label: "Falling", variant: "rose", Icon: TrendingDown },
  steady: { label: "Steady", variant: "neutral", Icon: Minus },
};

const pct = (value: number | null | undefined) =>
  value === null || value === undefined ? "n/a" : `${value >= 0 ? "+" : ""}${Math.round(value * 100)}%`;

/** A small line of the weekly curve. Plain SVG: no chart library for a 26-point sparkline. */
export function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const width = 120;
  const height = 32;
  const max = Math.max(...values, 1);
  const points = values
    .map((v, i) => `${((i / (values.length - 1)) * width).toFixed(1)},${(height - (v / max) * (height - 2) - 1).toFixed(1)}`)
    .join(" ");
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="h-8 w-28" role="img" aria-label="Search interest, last weeks">
      <polyline points={points} fill="none" stroke="#2dd4bf" strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/** Each of the client's own products with where its Google search interest is heading. Always filled once a
 *  reading exists, so the screen is useful before any outside trend has matched a product. */
export function ProductDemandSection({ items }: { items: ProductDemandTrend[] }) {
  if (items.length === 0) return null;
  return (
    <section className="space-y-3" aria-label="Your products in the market">
      <div>
        <h2 className="text-base font-semibold text-white">Your products in the market</h2>
        <p className="text-xs text-white/50">
          How much people are searching for each of your products on Google, and which way it is heading. 50 means flat; higher
          is rising demand.
        </p>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {items.map((item) => {
          const direction = DIRECTION[item.direction ?? "steady"] ?? DIRECTION.steady;
          return (
            <GlassCard key={`${item.product_id}`} className="p-5 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h3 className="truncate text-sm font-semibold text-white">
                    <Link href={`/products/${item.product_id}`} className="hover:text-teal-300">
                      {item.product_name}
                    </Link>
                  </h3>
                  <p className="truncate text-[11px] text-white/40">
                    {item.read_as ? `Read as the broader search “${item.read_as}”` : `Google search: “${item.keyword}”`}
                  </p>
                </div>
                <StatusBadge label={direction.label} variant={direction.variant} size="sm" />
              </div>
              <div className="flex items-end justify-between gap-3">
                <div>
                  <span className="text-2xl font-bold text-white">{Math.round(item.score)}</span>
                  <span className="text-xs text-white/40"> / 100</span>
                </div>
                <Sparkline values={item.curve} />
              </div>
              <div className="grid grid-cols-3 gap-2 text-[11px] font-mono">
                <div>
                  <span className="block text-white/30">4 weeks</span>
                  <span className="text-white/80">{pct(item.momentum_4w)}</span>
                </div>
                <div>
                  <span className="block text-white/30">12 weeks</span>
                  <span className="text-white/80">{pct(item.momentum_12w)}</span>
                </div>
                <div>
                  <span className="block text-white/30">vs last year</span>
                  <span className="text-white/80">{pct(item.yoy)}</span>
                </div>
              </div>
            </GlassCard>
          );
        })}
      </div>
    </section>
  );
}
