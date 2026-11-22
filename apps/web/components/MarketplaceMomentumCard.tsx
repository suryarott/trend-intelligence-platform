"use client";

import React, { useEffect, useState } from "react";
import { BarChart3 } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { getMarketplaceMomentum, MarketplaceMomentum, MarketplaceMovement } from "@/lib/api";
import { formatNumber } from "@/lib/utils";

const CHARTS: Record<string, string> = { bestsellers: "Best Sellers", "new-releases": "New Releases" };

function safeUrl(url: string | null | undefined): string | undefined {
  return url && url.startsWith("https://") ? url : undefined;
}

/** Where the movement was seen: "Amazon Best Sellers · kitchen" or "Amazon search “garlic press”". */
export function listingLabel(mv: MarketplaceMovement): string {
  if (mv.source === "scrape_search") return `Amazon search “${mv.listing}”`;
  const [chart, category] = mv.listing.split("/", 2);
  const name = `Amazon ${CHARTS[chart] ?? chart}`;
  return category ? `${name} · ${category.replace(/-/g, " ")}` : name;
}

/** What moved, as numbers only (the scraper publishes no verdicts until its backtest supports one). */
export function movementText(mv: MarketplaceMovement): string {
  if (mv.metric === "review_velocity") return `${formatNumber(mv.value, { maximumFractionDigits: 1 })} new reviews a day`;
  if (mv.metric === "new_on_chart") return mv.source === "scrape_search" ? `New in the top 10 at #${mv.value}` : `New on the chart at #${mv.value}`;
  const where = mv.rank !== null ? ` to #${mv.rank}` : "";
  return `${mv.value >= 0 ? "Up" : "Down"} ${Math.abs(mv.value)} places${where}`;
}

/** How the product's Amazon listing moved on the charts and in keyword search over the last two weeks, from the product scraper's
 *  daily signals. Matched by the product's ASIN (its SKU or external ID). */
export function MarketplaceMomentumCard({ token, productId }: { token: string; productId: string }) {
  const [data, setData] = useState<MarketplaceMomentum | null | undefined>(undefined); // undefined = loading, null = failed

  useEffect(() => {
    let cancelled = false;
    getMarketplaceMomentum(token, productId)
      .then((d) => !cancelled && setData(d))
      .catch(() => !cancelled && setData(null));
    return () => {
      cancelled = true;
    };
  }, [token, productId]);

  if (data === undefined) return null;

  return (
    <GlassCard className="p-6 space-y-4">
      <div className="flex items-center gap-2.5">
        <BarChart3 className="h-4 w-4 text-teal-400" />
        <h3 className="text-base font-semibold text-white">Marketplace Momentum (Amazon)</h3>
      </div>

      {data === null && <p className="text-sm text-white/40">Marketplace movements could not be loaded. Try again later.</p>}
      {data && data.asin === null && (
        <p className="text-sm text-white/40">
          Add the product&apos;s Amazon ASIN as its SKU or external ID to see how its listing moves on Amazon&apos;s charts and in search.
        </p>
      )}
      {data && data.asin !== null && data.movements.length === 0 && (
        <p className="text-sm text-white/40">
          No chart or search movement for {data.asin} in the last {data.window_days} days.
        </p>
      )}
      {data && data.movements.length > 0 && (
        <>
          <ul className="divide-y divide-white/5">
            {data.movements.map((mv) => {
              const href = safeUrl(mv.url);
              return (
                <li key={`${mv.source}|${mv.listing}|${mv.metric}`} className="flex flex-wrap items-baseline justify-between gap-2 py-2 text-sm">
                  <span className="text-white/90">{movementText(mv)}</span>
                  <span className="text-xs text-white/40">
                    {href ? (
                      <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-teal-300">{listingLabel(mv)}</a>
                    ) : (
                      listingLabel(mv)
                    )}
                    {" · "}
                    {mv.day}
                  </span>
                </li>
              );
            })}
          </ul>
          <p className="text-[11px] text-white/40">
            {data.asin}, last {data.window_days} days, newest reading per listing. Shown for information: it changes this
            product&apos;s opportunity score only once a scoring rule version that uses it is published.
          </p>
        </>
      )}
    </GlassCard>
  );
}
