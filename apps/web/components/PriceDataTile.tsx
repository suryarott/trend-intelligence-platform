"use client";

import React, { useEffect, useState } from "react";
import { Tag } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { PriceDataSpend, getPriceDataSpend } from "@/lib/api";
import { plural } from "@/lib/utils";

/** What competitor price data cost: Google Shopping searches through DataForSEO, shared by every client that follows the same phrase. */
export function PriceDataTile({ token }: { token: string }) {
  const [spend, setSpend] = useState<PriceDataSpend | null>(null);

  useEffect(() => {
    getPriceDataSpend(token).then(setSpend).catch(() => setSpend(null)); // a missing tile is better than an error on the page it sits on
  }, [token]);

  if (!spend) return null;
  const nearCap = spend.daily_cap > 0 && spend.searches_today >= 0.8 * spend.daily_cap;
  return (
    <GlassCard className="p-6 space-y-3" aria-label="Price data cost">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-mono text-teal-300">
          <Tag className="h-3.5 w-3.5" />
          <span>COMPETITOR PRICE DATA, LAST 7 DAYS</span>
        </div>
        <span className={spend.enabled ? "text-[11px] text-emerald-300" : "text-[11px] text-rose-300"}>
          {spend.enabled ? "switched on" : "switched off (no new searches)"}
        </span>
      </div>
      <p className="text-2xl font-extrabold text-white">${spend.cost_7d_usd.toFixed(2)}</p>
      <p className="text-xs text-white/60">
        {plural(spend.searches_7d, "search", "searches")} for {plural(spend.phrases_7d, "phrase")}
        {spend.failed_7d > 0 ? `, ${spend.failed_7d} failed` : ""}. Today {spend.searches_today} of the {spend.daily_cap} a day allowed.
        {nearCap && <span className="ml-1 text-amber-300">Close to today’s limit: the rest wait until tomorrow.</span>}
      </p>
    </GlassCard>
  );
}
