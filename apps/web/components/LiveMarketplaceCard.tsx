"use client";

import React, { useEffect, useState } from "react";
import { Loader2, ShoppingBag } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { getProductLiveData, LiveData, LiveListing } from "@/lib/api";
import { formatCurrency, formatNumber } from "@/lib/utils";

export const POLL_MS = 5000;
const PER_MARKETPLACE = 5;

function safeUrl(url: string): string | undefined {
  return url.startsWith("https://") ? url : undefined;
}

/** "amazon" -> "Amazon", "tatacliq" -> "Tatacliq". */
export function marketplaceName(marketplace: string): string {
  return marketplace.charAt(0).toUpperCase() + marketplace.slice(1);
}

/** The first PER_MARKETPLACE results of each marketplace, in the order the API sends them (marketplace, then rank). */
export function byMarketplace(listings: LiveListing[]): [string, LiveListing[]][] {
  const groups = new Map<string, LiveListing[]>();
  for (const row of listings) {
    const rows = groups.get(row.marketplace) ?? [];
    if (rows.length < PER_MARKETPLACE) rows.push(row);
    groups.set(row.marketplace, rows);
  }
  return [...groups.entries()];
}

/** What the product's search phrase shows on the market's marketplaces right now. A new product's phrase is read within a minute or
 *  two of adding it (an on-demand scrape); the card polls while that runs, then shows the results. */
export function LiveMarketplaceCard({ token, productId }: { token: string; productId: string }) {
  const [data, setData] = useState<LiveData | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () =>
      getProductLiveData(token, productId)
        .then((d) => {
          if (cancelled) return;
          setData(d);
          if (d.status === "collecting") timer = setTimeout(load, POLL_MS);
        })
        .catch(() => !cancelled && setData(null));
    load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [token, productId]);

  if (!data || data.status === "none") return null;

  return (
    <GlassCard className="p-6 space-y-4">
      <div className="flex items-center gap-2.5">
        <ShoppingBag className="h-4 w-4 text-teal-400" />
        <h3 className="text-base font-semibold text-white">Marketplaces now</h3>
        {data.phrase && <span className="text-xs text-white/40">“{data.phrase}”</span>}
      </div>

      {data.status === "collecting" && (
        <p className="flex items-center gap-2 text-sm text-white/60">
          <Loader2 className="h-4 w-4 animate-spin" /> Collecting live marketplace data. This takes a minute or two.
        </p>
      )}
      {data.status === "failed" && (
        <p className="text-sm text-white/40">The live read did not work this time. The daily marketplace run will read it tomorrow.</p>
      )}

      {data.listings.length > 0 && (
        <div className="space-y-4">
          {data.captured_on && <p className="text-xs text-white/30">Read on {data.captured_on}</p>}
          {byMarketplace(data.listings).map(([marketplace, rows]) => (
            <div key={marketplace} className="space-y-1.5">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-white/50">{marketplaceName(marketplace)}</h4>
              <ul className="space-y-1">
                {rows.map((row) => (
                  <li key={`${row.rank}-${row.url}`} className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="min-w-0 truncate text-white/80">
                      <span className="mr-2 font-mono text-white/30">#{row.rank}</span>
                      <a href={safeUrl(row.url)} target="_blank" rel="noopener noreferrer" className="hover:text-teal-300">
                        {row.title}
                      </a>
                    </span>
                    <span className="shrink-0 font-mono text-white">
                      {formatCurrency(row.price, row.currency)}
                      {row.rating !== null && (
                        <span className="ml-2 text-white/40">
                          ★ {formatNumber(row.rating, { maximumFractionDigits: 1 })}
                          {row.rating_count !== null && ` (${formatNumber(row.rating_count)})`}
                        </span>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </GlassCard>
  );
}
