"use client";

import React, { useEffect, useState } from "react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { TrendingUp } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { StatusBadge, StatusVariant } from "./StatusBadge";
import { getProductMarketTrend, MarketTrend } from "@/lib/api";
import { formatRelativeTime } from "@/lib/utils";

const DIRECTION: Record<string, { label: string; variant: StatusVariant }> = {
  rising: { label: "Rising", variant: "emerald" },
  falling: { label: "Falling", variant: "rose" },
  steady: { label: "Steady", variant: "neutral" },
};

const pct = (value: number | null | undefined) =>
  value === null || value === undefined ? "n/a" : `${value >= 0 ? "+" : ""}${Math.round(value * 100)}%`;

/** The product's Google Trends reading: where search interest is heading. It is
 *  what lifts or trims this product's opportunity score and restock size once the
 *  scoring rules that use it are published. The forecasting engine reads it within hours of the
 *  product being added, then refreshes it about weekly. */
export function MarketTrendCard({ token, productId }: { token: string; productId: string }) {
  const [trend, setTrend] = useState<MarketTrend | null | undefined>(undefined); // undefined = loading

  useEffect(() => {
    let cancelled = false;
    getProductMarketTrend(token, productId)
      .then((t) => !cancelled && setTrend(t))
      .catch(() => !cancelled && setTrend(null));
    return () => {
      cancelled = true;
    };
  }, [token, productId]);

  if (trend === undefined) return null;

  const direction = trend?.direction ? DIRECTION[trend.direction] : null;
  const weeks = (trend?.series ?? []).slice(-104).map(([date, interest]) => ({ date, interest }));

  return (
    <GlassCard className="p-6 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <TrendingUp className="h-4 w-4 text-teal-400" />
          <h3 className="text-base font-semibold text-white">Market Trend (Google search interest)</h3>
        </div>
        {direction && <StatusBadge label={direction.label} variant={direction.variant} />}
      </div>

      {!trend && (
        <p className="text-sm text-white/40">
          Not read yet. Search interest for a new product is fetched from Google Trends within a few hours of adding
          it, then refreshed about weekly.
        </p>
      )}
      {trend && trend.status === "no_data" && (
        <p className="text-sm text-white/40">
          Too little Google search interest in “{trend.keyword}” to read a trend. It plays no part in this
          product&apos;s scores.
        </p>
      )}
      {trend && trend.status === "failed" && (
        <p className="text-sm text-white/40">Google Trends could not be read for “{trend.keyword}” this week. It will be retried.</p>
      )}

      {trend && (trend.status === "ok" || trend.status === "broader") && trend.score !== null && (
        <>
          {trend.status === "broader" && (
            <p className="text-xs text-amber-300/80">
              Too little Google search interest in “{trend.keyword}”, so this shows the closest broader search,
              “{trend.metrics?.read_as}”. It does not change this product&apos;s scores.
            </p>
          )}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono">
            <div>
              <span className="text-white/30 block">Trend score</span>
              <span className="text-white font-bold text-lg">{Math.round(trend.score)}</span>
              <span className="text-white/30"> / 100 (50 = flat)</span>
            </div>
            <div>
              <span className="text-white/30 block">Last 4 weeks</span>
              <span className="text-white/80">{pct(trend.metrics?.momentum_4w)}</span>
            </div>
            <div>
              <span className="text-white/30 block">Last 12 weeks</span>
              <span className="text-white/80">{pct(trend.metrics?.momentum_12w)}</span>
            </div>
            <div>
              <span className="text-white/30 block">Vs same weeks last year</span>
              <span className="text-white/80">{pct(trend.metrics?.yoy)}</span>
            </div>
          </div>

          <div className="h-36 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={weeks}>
                <XAxis dataKey="date" hide />
                <YAxis domain={[0, 100]} hide />
                <Tooltip
                  contentStyle={{ background: "#0d1117", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 12 }}
                  formatter={(value) => [value, "Interest"]}
                />
                <Area type="monotone" dataKey="interest" stroke="#2dd4bf" fill="#2dd4bf" fillOpacity={0.15} strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
          <p className="text-[11px] text-white/40">
            Google Trends for “{trend.status === "broader" ? trend.metrics?.read_as : trend.keyword}”, last two years, 100 = its own peak. Read{" "}
            {formatRelativeTime(trend.fetched_at)} via {trend.source === "pytrends" ? "pytrends" : "DataForSEO"}.
          </p>
        </>
      )}
    </GlassCard>
  );
}
