"use client";

import React, { useEffect, useState } from "react";
import { AtSign, ExternalLink, Factory } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ProductImage } from "@/components/ProductImage";
import { ApiError, BrandAccount, getBrandAccounts, getSupplierOffers, SupplierOffer, SupplierOffersOut } from "@/lib/api";
import { count, formatCurrency } from "@/lib/utils";

const SITE: Record<string, string> = { alibaba: "Alibaba", aliexpress: "AliExpress" };
const PLATFORM: Record<string, string> = { youtube: "YouTube", tiktok: "TikTok" };

function useLoaded<T>(load: (token: string) => Promise<T>, token: string, failed: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    load(token).then((value) => { if (live) setData(value); }).catch((err) => { if (live) setError(err instanceof ApiError ? err.message : failed); });
    return () => { live = false; };
  }, [load, token, failed]);
  return { data, error };
}

/** The facts the site gave for an offer, in words; a fact it did not give is left out. */
export function offerFacts(o: SupplierOffer): string[] {
  const facts: string[] = [];
  if (o.min_order !== null) facts.push(`Minimum order ${count(o.min_order)}${o.order_unit ? ` ${o.order_unit}` : ""}`);
  if (o.sold_count !== null) facts.push(`${count(o.sold_count)} sold`);
  if (o.reorder_rate_pct !== null) facts.push(`${o.reorder_rate_pct}% of buyers reorder`);
  if (o.supplier_years !== null) facts.push(`${count(o.supplier_years)} ${o.supplier_years === 1 ? "year" : "years"} on the site`);
  if (o.verified_supplier) facts.push("Verified supplier");
  if (o.rating !== null) facts.push(`Rated ${o.rating} of 5`);
  return facts;
}

/** What the client's own products cost on Alibaba and AliExpress, with what each site says about the supplier. */
export function SupplierOffers({ token }: { token: string }) {
  const { data, error } = useLoaded<SupplierOffersOut>(getSupplierOffers, token, "Could not load supplier offers.");
  const [chosen, setChosen] = useState<string | null>(null);
  const shown = data?.phrases.find((p) => p.phrase === chosen) ?? data?.phrases[0];
  return (
    <section className="space-y-3">
      <div>
        <h2 className="flex items-center gap-2 text-lg font-bold text-white"><Factory className="h-4 w-4 text-teal-300" />Suppliers for your products</h2>
        <p className="mt-1 text-sm text-white/45">The first offers Alibaba and AliExpress show for each of your product phrases, read about once a week. Prices are before shipping and duty.</p>
      </div>
      {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
      {!data && !error && <p className="text-sm text-white/45">Loading supplier offers…</p>}
      {data && !shown && <GlassCard className="p-6 text-sm leading-6 text-white/50">No supplier offers yet for your {count(data.tracked)} {data.tracked === 1 ? "phrase" : "phrases"}. They appear after the next weekly read.</GlassCard>}
      {data && data.phrases.length > 1 && (
        <div className="flex flex-wrap gap-2">
          {data.phrases.map((p) => <button key={p.phrase} type="button" aria-pressed={p === shown} onClick={() => setChosen(p.phrase)}
            className={`rounded-full border px-3 py-1.5 text-xs ${p === shown ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/[0.08] bg-white/[0.03] text-white/70"}`}>{p.phrase}</button>)}
        </div>
      )}
      {shown && <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{shown.offers.map((o) => <GlassCard key={`${o.site}-${o.url}`} className="p-4">
        <div className="flex items-start gap-3">
          <ProductImage src={o.image_url} category={null} alt="" contain className="h-14 w-14 shrink-0 rounded-lg" iconClassName="h-5 w-5" />
          <div className="min-w-0">
            <a href={o.url} target="_blank" rel="noopener noreferrer" className="line-clamp-2 text-sm font-semibold text-white hover:text-teal-200">{o.title} <ExternalLink className="inline h-3 w-3" aria-hidden /></a>
            <div className="mt-1 truncate text-xs text-white/45">{[SITE[o.site] ?? o.site, o.supplier, o.supplier_country].filter(Boolean).join(" · ")}</div>
          </div>
        </div>
        <div className="mt-3 text-lg font-bold text-teal-200">{formatCurrency(o.price, o.currency)}{o.price_max !== null && o.price_max > o.price && ` to ${formatCurrency(o.price_max, o.currency)}`}</div>
        <p className="mt-2 border-t border-white/[0.06] pt-3 text-xs leading-5 text-white/60">{offerFacts(o).join(" · ") || "The site gave no supplier details for this offer."}</p>
        <p className="mt-1 text-xs text-white/35">Read {o.read_on}</p>
      </GlassCard>)}</div>}
    </section>
  );
}

/** The public YouTube and TikTok accounts the market data team follows: followers, how they changed, and the newest posts. */
export function BrandAccounts({ token }: { token: string }) {
  const { data, error } = useLoaded<BrandAccount[]>(getBrandAccounts, token, "Could not load the brand accounts.");
  return (
    <section className="space-y-3">
      <div>
        <h2 className="flex items-center gap-2 text-lg font-bold text-white"><AtSign className="h-4 w-4 text-indigo-300" />Brand accounts</h2>
        <p className="mt-1 text-sm text-white/45">Public YouTube and TikTok accounts of brands in your market, with their followers and newest posts.</p>
      </div>
      {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
      {!data && !error && <p className="text-sm text-white/45">Loading brand accounts…</p>}
      {data?.length === 0 && <GlassCard className="p-6 text-sm leading-6 text-white/50">No brand accounts are followed yet. Send us the YouTube or TikTok accounts you want to watch.</GlassCard>}
      {data && data.length > 0 && <div className="grid gap-3 lg:grid-cols-2">{data.map((a) => <GlassCard key={a.account} className="p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <a href={a.url} target="_blank" rel="noopener noreferrer" className="font-semibold text-white hover:text-teal-200">{a.title || a.handle} <ExternalLink className="inline h-3 w-3" aria-hidden /></a>
            <div className="mt-1 truncate text-xs text-white/45">{PLATFORM[a.platform] ?? a.platform} · {a.handle}{a.verified && " · verified"}</div>
          </div>
          <div className="shrink-0 text-right">
            <div className="text-lg font-bold text-white">{a.followers === null ? "Not shown" : count(a.followers)}</div>
            <div className="text-xs text-white/45">followers</div>
          </div>
        </div>
        {a.followers_gained !== null && <p className="mt-2 text-xs text-white/60">{a.followers_gained > 0 ? "+" : ""}{count(a.followers_gained)} since {a.gained_since}</p>}
        {a.posts.length > 0 && <ul className="mt-3 space-y-2 border-t border-white/[0.06] pt-3 text-xs">{a.posts.map((p) => <li key={p.url} className="flex justify-between gap-3">
          <a href={p.url} target="_blank" rel="noopener noreferrer" className="min-w-0 truncate text-white/75 hover:text-white">{p.title || "Untitled post"}</a>
          <span className="shrink-0 text-white/45">{[p.views !== null && `${count(p.views)} views`, p.posted_on].filter(Boolean).join(" · ")}</span>
        </li>)}</ul>}
        <p className="mt-2 text-xs text-white/35">Read {a.read_on}</p>
      </GlassCard>)}</div>}
    </section>
  );
}
