"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Download, ExternalLink, Loader2, TrendingUp } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ProductImage } from "@/components/ProductImage";
import { ApiError, downloadUpsideCsv, getUpside, MetaAds, Upside, UpsideChecks, UpsideItem, UpsideMeasurement } from "@/lib/api";
import { count, formatCurrency } from "@/lib/utils";
import { MARKET } from "@/lib/market";

const PLATFORM: Record<string, string> = { tiktok: "TikTok", instagram: "Instagram" };
const SHOWN = 12;

/** One line each for what a part rests on, so the score can be checked. */
export function salesLine(item: UpsideItem): string {
  const bits: string[] = [];
  const bought = item.bought_past_month, before = item.bought_before;
  if (bought != null) bits.push(before ? `${count(bought)} bought last month, ${bought > before ? "up from" : bought < before ? "down from" : "same as"} ${count(before)}` : `${count(bought)} bought last month`);
  if (item.reviews_per_day != null && item.reviews_per_day > 0) bits.push(`+${item.reviews_per_day} reviews a day`);
  if (item.chart_rank != null) bits.push(`#${item.chart_rank} in ${item.chart}${item.chart_change ? (item.chart_change > 0 ? `, up ${item.chart_change} places` : `, down ${-item.chart_change} places`) : item.new_on_chart ? ", new on the chart" : ""}`);
  return bits.join(" · ") || "No sales figures yet";
}

export function viralityLine(item: UpsideItem): string {
  const bits = Object.entries(item.social_growth_pct).sort((a, b) => b[1] - a[1]).map(([p, pct]) => `${PLATFORM[p] ?? p} posts ${pct > 0 ? "+" : ""}${pct.toFixed(1)}% a week`);
  if (item.views_per_day != null) bits.push(`${count(item.views_per_day)} video views a day`);
  if (bits.length && item.social_phrase && item.social_phrase !== item.phrase) bits.push(`for “${item.social_phrase}”, named in its title`);
  if (item.creator_mentions) bits.push(`posted by ${item.creator_mentions} tracked creator${item.creator_mentions === 1 ? "" : "s"} (${item.mentioned_by.map((h) => `@${h}`).join(", ")})`);
  if (item.virality == null) {
    const why = item.social_phrase ? `no signals yet for “${item.social_phrase}”` : "its title names none of your search phrases, so there is nothing to measure yet";
    return `No virality score: ${why} (counted as 50).${bits.length ? ` Seen: ${bits.join(" · ")}` : ""}`;
  }
  return bits.join(" · ") || `Virality is the trend-strength formula for “${item.social_phrase}”: see how the score is worked out.`;
}

/** A marketplace's name for people: "flipkart" -> "Flipkart"; Amazon is the market's own ("Amazon India"). */
export function marketplaceName(marketplace: string | undefined): string {
  if (!marketplace || marketplace === "amazon") return MARKET.amazon;
  return marketplace.charAt(0).toUpperCase() + marketplace.slice(1);
}

/** Ad pressure in words: how much of the newest search for its phrase (or of its list page) was sponsored. Shown, not scored. */
export function adLine(item: UpsideItem): string | null {
  const ads = item.ad_pressure;
  if (!ads) return null;
  const where = !ads.marketplace || ads.marketplace === "amazon" ? `the ${MARKET.amazon} search for “${ads.phrase}”` : `the ${marketplaceName(ads.marketplace)} page “${ads.phrase}”`;
  return `Ads: ${Math.round(ads.share * 100)}% of ${ads.results} results sponsored in ${where} (not in the score)`;
}

/** Meta ads in words: the brands running Facebook and Instagram ads for the phrase now. Shown, not scored. */
export function metaAdsLine(ads: MetaAds | null | undefined): string | null {
  if (!ads) return null;
  const counted = ads.active_ads != null ? `${count(ads.active_ads)} active ad${ads.active_ads === 1 ? "" : "s"}` : null;
  if (ads.brands_searched === false) {
    return counted ? `Meta ads: ${counted} for “${ads.phrase}” on Facebook and Instagram (counted ${ads.active_ads_on}, not in the score)` : null;
  }
  if (ads.advertisers === 0) return `Meta ads: no brands advertising “${ads.phrase}” on Facebook or Instagram (searched ${ads.captured_on})`;
  const brands = `${ads.advertisers} brand${ads.advertisers === 1 ? "" : "s"}`;
  const fresh = ads.new_advertisers ? `, ${ads.new_advertisers} new this week` : "";
  const total = counted ? `, ${counted} in all` : "";
  return `Meta ads: ${brands} advertising “${ads.phrase}” on Facebook and Instagram${fresh}${total} (searched ${ads.captured_on}, not in the score)`;
}

/** The Meta ads line and its top brands, each linked to its ads in Meta's Ad Library. */
export function MetaAdsNote({ ads }: { ads: MetaAds | null | undefined }) {
  const line = metaAdsLine(ads);
  if (!ads || !line) return null;
  return (
    <p className="text-[11px] text-white/45" title="Brands among the active ads Meta shows first for this phrase, by reach: the biggest advertisers, not every one.">
      {line}
      {ads.top.length > 0 && <>. Top: {ads.top.map((b, i) => (
        <React.Fragment key={`${b.name}-${i}`}>
          {i > 0 && ", "}
          {b.url ? <a href={b.url} target="_blank" rel="noopener noreferrer" className="underline decoration-white/20 hover:text-white/70">{b.name}</a> : b.name} ({b.ads})
        </React.Fragment>
      ))}</>}
    </p>
  );
}

export function returnsLine(item: UpsideItem): string {
  if (item.price == null || item.unit_margin == null) return "No price yet";
  const unit = `${formatCurrency(item.price)} − ${formatCurrency(item.referral_fee ?? 0)} referral − ${formatCurrency(item.fulfilment_fee ?? 0)} fulfilment − ${formatCurrency(item.supplier_cost ?? 0)} supplier = ${formatCurrency(item.unit_margin)} a unit`;
  return item.monthly_upside != null ? `${unit} × ${count(item.bought_past_month ?? 0)} = about ${formatCurrency(item.monthly_upside)} a month` : `${unit}. ${item.marketplace && item.marketplace !== "amazon" ? marketplaceName(item.marketplace) : "Amazon"} shows no monthly sales for this listing, so there is no monthly figure.`;
}

/** The returns figure itself (not a rank: returns are not in the score): a month when Amazon shows monthly sales, else a unit. */
export function returnsValue(item: UpsideItem): string {
  if (item.monthly_upside != null) return `about ${formatCurrency(item.monthly_upside)} a month`;
  return item.unit_margin != null ? `${formatCurrency(item.unit_margin)} a unit` : "no price yet";
}

const MEASUREMENT: Record<string, { label: string; format: (v: number) => string }> = {
  bought: { label: "Bought last month (Amazon, rounded)", format: (v) => count(v) },
  sales_growth: { label: "Change in monthly sales since 5+ days earlier", format: (v) => `${v >= 0 ? "+" : ""}${Math.round(v * 100)}%` },
  reviews_per_day: { label: "Reviews gained a day", format: (v) => `${v}` },
  chart_place: { label: "Best Sellers chart place", format: (v) => `#${-v}` },
  chart_climb: { label: "Places climbed on the chart", format: (v) => (v >= 0 ? `+${v}` : `${v}`) },
  velocity: { label: "Velocity: fastest weekly growth a platform counts (+10% a week = 1)", format: (v) => v.toFixed(2) },
  persistence: { label: "Persistence: days since first seen ÷ 90", format: (v) => v.toFixed(2) },
  source_confirmation: { label: "Source confirmation: of Google Trends, DataForSEO, Apify", format: (v) => v.toFixed(2) },
  commercial_intent: { label: "Commercial intent: share with buying language (AI)", format: (v) => v.toFixed(2) },
  novelty: { label: "Novelty: how new the idea is (AI)", format: (v) => v.toFixed(2) },
  volatility_penalty: { label: "Volatility: swings in Google's weekly interest over 8 weeks", format: (v) => v.toFixed(2) },
  upside: { label: "Estimated monthly upside", format: (v) => formatCurrency(v) },
};
const PART_LABEL: Record<UpsideMeasurement["part"], string> = { sales_speed: "Sales speed", virality: "Virality", returns: "Est. returns" };

/** Every measurement behind the score: its value and where it ranks among the client's products. A part is the average of its ranks. */
export function Breakdown({ item }: { item: UpsideItem }) {
  const parts = (["sales_speed", "virality", "returns"] as const).map((part) => ({ part, rows: item.breakdown.filter((m) => m.part === part) }));
  return (
    <div className="space-y-3 rounded-xl bg-black/35 border border-white/[0.06] p-4 text-[11px]">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {parts.map(({ part, rows }) => (
          <div key={part} className="space-y-1.5 rounded-lg bg-white/[0.02] p-2.5 border border-white/[0.04]">
            <div className="flex justify-between font-semibold text-white/80 border-b border-white/[0.06] pb-1 text-xs">
              <span>{PART_LABEL[part]}{part === "returns" ? " (not in the score)" : ""}</span>
              <span className="font-mono text-teal-300">{item[part] == null ? (part === "returns" ? "no data" : "no data → counts as 50") : part === "virality" ? `${item[part]}/100 = 100 × the sum below` : `${item[part]}/100 = average of the ranks below`}</span>
            </div>
            <ul className="mt-1 space-y-1 text-[11px]">
              {rows.map((m) => (
                <li key={m.name} className="flex justify-between gap-2 text-white/50">
                  <span className="truncate">{MEASUREMENT[m.name]?.label ?? m.name}{m.basis ? <span className="block text-[10px] text-white/30 truncate">{m.basis}</span> : null}</span>
                  <span className="shrink-0 font-mono text-white/70">{m.value == null ? "no data" : m.weight != null ? `${MEASUREMENT[m.name]?.format(m.value) ?? m.value} × ${m.weight > 0 ? "" : "−"}${Math.round(Math.abs(m.weight) * 100)}%` : `${MEASUREMENT[m.name]?.format(m.value) ?? m.value} · rank ${m.percentile}/100`}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <p className="border-t border-white/[0.06] pt-2 text-white/40 leading-relaxed text-[10px]">Score = (sales speed + virality) ÷ 2 = ({item.sales_speed ?? 50} + {item.virality ?? 50}) ÷ 2 = {item.score}. Est. returns is shown for reference and is not part of the score. A rank is where the value sits among the products in this list (100 = highest). Virality is the trend-strength formula for {item.social_phrase ? `“${item.social_phrase}”` : "the product's phrase"}, from the signals we collect for it, so every product under one phrase shares it.</p>
    </div>
  );
}

const STAGE_STYLE: Record<UpsideItem["stage"], string> = {
  New: "border-sky-400/30 bg-sky-400/10 text-sky-200",
  Rising: "border-emerald-400/30 bg-emerald-400/10 text-emerald-200",
  Peaking: "border-amber-400/30 bg-amber-400/10 text-amber-200",
  Steady: "border-white/15 bg-white/[0.04] text-white/60",
  Fading: "border-rose-400/30 bg-rose-400/10 text-rose-200",
  "Not enough data": "border-white/10 bg-transparent text-white/40",
};

/** What the 28-day check has found so far, in one or two sentences. */
export function checksLine(c: UpsideChecks): string {
  if (c.checked === 0) return "No pick has been checked yet: each week's list is saved on Monday and compared with Amazon 28 days later.";
  const parts = `${c.rose} rose, ${c.held} held, ${c.fell} fell${c.gone ? `, ${c.gone} left the chart` : ""}`;
  const bands = c.top_rose_pct != null && c.bottom_rose_pct != null ? ` Of the top third by score ${c.top_rose_pct}% rose, of the bottom third ${c.bottom_rose_pct}%.` : "";
  return `Checked ${c.checked} past ${c.checked === 1 ? "pick" : "picks"} 28 days later: ${parts}.${bands}${c.enough ? "" : " The score counts as checked from 30 picks."}`;
}

function Part({ label, value, line }: { label: string; value: number | null; line: string }) {
  return (
    <div className="rounded-xl bg-black/25 border border-white/[0.05] p-3 space-y-1.5 flex flex-col justify-between">
      <div>
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className="font-medium text-white/70">{label}</span>
          <span className="font-mono text-xs font-semibold text-teal-300">{value == null ? "no data" : `${value}/100`}</span>
        </div>
        <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/[0.08]" role="progressbar" aria-label={`${label} part`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value ?? 50}>
          <div className={`h-full rounded-full transition-all ${value == null ? "bg-white/20" : "bg-gradient-to-r from-teal-400 to-indigo-400"}`} style={{ width: `${value ?? 50}%` }} />
        </div>
      </div>
      <p className="text-[11px] leading-relaxed text-white/50 pt-1 border-t border-white/[0.04]">{line}</p>
    </div>
  );
}

/** The marketplaces present in a list, Amazon first, for the filter chips. */
export function marketplacesOf(items: UpsideItem[]): string[] {
  const found = [...new Set(items.map((i) => i.marketplace ?? "amazon"))];
  return found.sort((a, b) => Number(b === "amazon") - Number(a === "amazon") || a.localeCompare(b));
}

/** The upside list. `phrases` limits it to products found under those phrases (Market discovery's chosen categories); `title` and
 * `emptyText` replace the industry wording for that use. With products from more than one marketplace, chips filter by marketplace. */
export function UpsideList({ token, phrases, title, emptyText }: { token: string; phrases?: string[]; title?: string; emptyText?: string }) {
  const [data, setData] = useState<Upside | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [marketplace, setMarketplace] = useState<string | null>(null);

  const load = useCallback(() => {
    getUpside(token).then((value) => { setData(value); setError(null); }).catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the products with upside."));
  }, [token]);
  useEffect(() => { load(); }, [load]);

  const scoped = data ? data.items.filter((i) => !phrases || (i.phrase != null && phrases.includes(i.phrase))) : [];
  const marketplaces = marketplacesOf(scoped);
  const shown = scoped.filter((i) => !marketplace || (i.marketplace ?? "amazon") === marketplace);
  const items = all ? shown : shown.slice(0, SHOWN);
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="max-w-3xl">
          <h2 className="flex items-center gap-2 text-base font-semibold text-white"><TrendingUp className="h-4 w-4 text-teal-300" />{title ?? "Products with upside in your industries"}</h2>
          {data && <p className="mt-1 text-xs leading-5 text-white/60">{checksLine(data.checks)}</p>}
        </div>
        {data && data.items.length > 0 && (
          <button type="button" disabled={downloading} onClick={() => { setDownloading(true); downloadUpsideCsv(token).catch(() => setError("Could not download the spreadsheet.")).finally(() => setDownloading(false)); }} className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-white/70 hover:text-white disabled:opacity-50">
            {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />} Download spreadsheet
          </button>
        )}
      </div>
      {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
      {!data && !error && <div className="grid gap-4 md:grid-cols-2">{[0, 1].map((i) => <GlassCard key={i} className="h-56 animate-pulse p-6"><span /></GlassCard>)}</div>}
      {marketplaces.length > 1 && (
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by marketplace">
          {[null, ...marketplaces].map((m) => (
            <button key={m ?? "all"} type="button" aria-pressed={marketplace === m} onClick={() => setMarketplace(m)} className={`rounded-full border px-3 py-1 text-[11px] ${marketplace === m ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/[0.08] text-white/55 hover:text-white"}`}>
              {m == null ? "All marketplaces" : marketplaceName(m)}
            </button>
          ))}
        </div>
      )}
      {data && scoped.length === 0 && (
        <GlassCard className="p-6 text-sm text-white/55">
          {emptyText ?? (data.industries.length ? "No market products collected for your industries yet. They appear once the weekly Amazon Best Sellers and market-idea searches have run." : "Choose your industries in your organization settings to see the products selling in them.")}
        </GlassCard>
      )}
      {items.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2">
          {items.map((item) => (
            <GlassCard key={item.asin} hoverEffect className="flex flex-col justify-between gap-4 p-5 rounded-2xl border border-white/[0.08] hover:border-teal-500/25 transition-all">
              <div className="space-y-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex items-start gap-3.5 min-w-0 flex-1">
                    <ProductImage src={item.image_url} category={null} alt="" contain className="h-16 w-16 shrink-0 rounded-xl bg-black/40 border border-white/[0.08] p-1" iconClassName="h-6 w-6" />
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <a href={item.url} target="_blank" rel="noopener noreferrer" title={item.title} className="line-clamp-2 text-sm font-semibold leading-snug text-white hover:text-teal-300 transition-colors inline-flex items-center gap-1.5">
                        <span>{item.title}</span>
                        <ExternalLink className="inline h-3 w-3 shrink-0 text-white/40" />
                      </a>
                      <div className="flex flex-wrap items-center gap-2 text-[11px]">
                        <span className="text-white/50 font-medium">{item.phrase ? `Found under “${item.phrase}”` : item.chart ? `On the ${item.chart} Best Sellers chart` : MARKET.amazon}</span>
                        {item.marketplace && item.marketplace !== "amazon" && <span className="rounded-md border border-indigo-400/30 bg-indigo-400/10 px-2 py-0.5 text-indigo-200">{marketplaceName(item.marketplace)}</span>}
                        {item.price != null && (
                          <span className="px-2 py-0.5 rounded-md bg-white/[0.06] text-white/90 font-mono font-medium">
                            {formatCurrency(item.price)}
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className={`rounded-full border px-2.5 py-0.5 text-[10px] font-mono font-medium ${STAGE_STYLE[item.stage]}`}>{item.stage}</span>
                        <span className="text-white/45 text-[11px]">{item.stage_reason}</span>
                      </div>
                      {adLine(item) && <p className="text-[11px] text-white/45" title="A crowded ad auction makes a product costlier to launch. Competitors' real ad spend is not public.">{adLine(item)}</p>}
                      <MetaAdsNote ads={item.meta_ads} />
                    </div>
                  </div>
                  <div className="shrink-0 text-center rounded-2xl bg-teal-500/10 border border-teal-500/20 px-3.5 py-2.5 min-w-[96px]">
                    <div className="text-[10px] font-mono text-teal-400 uppercase tracking-wider">Upside Score</div>
                    <div className="text-2xl font-black text-white font-mono mt-0.5 tracking-tight">{item.score}<span className="text-xs font-normal text-white/40">/100</span></div>
                    <div className={`text-[10px] mt-0.5 font-medium ${data?.checks.enough ? "text-emerald-300" : "text-amber-300"}`} title={data ? checksLine(data.checks) : undefined}>{data?.checks.enough ? `checked on ${data.checks.checked} picks` : "not yet checked"}</div>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 border-t border-white/[0.06] pt-3.5">
                  <Part label="Sales speed" value={item.sales_speed} line={salesLine(item)} />
                  <Part label="Virality" value={item.virality} line={viralityLine(item)} />
                  <div className="rounded-xl bg-black/25 border border-white/[0.05] p-3 space-y-1.5 flex flex-col justify-between">
                    <div>
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-medium text-white/70">Est. returns (not in the score)</span>
                        <span className="font-mono text-xs font-semibold text-emerald-300">{returnsValue(item)}</span>
                      </div>
                      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/[0.08]" role="progressbar" aria-label="Est. returns part" aria-valuemin={0} aria-valuemax={100} aria-valuenow={item.returns ?? 50}>
                        <div className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-teal-400 transition-all" style={{ width: `${item.returns ?? 50}%` }} />
                      </div>
                    </div>
                    <p className="text-[11px] leading-relaxed text-white/50 pt-1 border-t border-white/[0.04]">{returnsLine(item)}</p>
                  </div>
                </div>
              </div>

              <details className="group rounded-xl bg-white/[0.015] border border-white/[0.05] p-3 transition-colors">
                <summary className="cursor-pointer text-[11px] font-medium text-teal-300 hover:text-teal-200 list-none flex items-center justify-between">
                  <span>How the score is worked out</span>
                  <span className="text-white/40 text-[10px] group-open:rotate-180 transition-transform">▼</span>
                </summary>
                <div className="mt-3"><Breakdown item={item} /></div>
              </details>
            </GlassCard>
          ))}
        </div>
      )}
      {shown.length > SHOWN && (
        <button type="button" onClick={() => setAll(!all)} className="text-xs text-teal-300 hover:text-teal-200">{all ? "Show fewer" : `Show all ${shown.length}`}</button>
      )}
    </section>
  );
}
