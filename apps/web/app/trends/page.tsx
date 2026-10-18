"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { isLowVolume, momentumPercent, searchLevel, socialLines } from "@/lib/marketCard";
import { MARKET } from "@/lib/market";
import { ApiError, createResearchReport, Discovery, getDiscovery, getPipelineInsights, getResearchReport, listResearchReports, ProductInsight, ResearchLocation, ResearchReport, ResearchReportSummary } from "@/lib/api";
import { emergingItems, EmergingSource } from "@/lib/emerging";
import { useRequireSession } from "@/lib/session";
import { ArrowDownRight, ArrowRight, ArrowUpRight, Globe2, Loader2, Radio, RefreshCw, Sparkles, TrendingUp } from "lucide-react";

const COUNTRIES: { value: ResearchLocation; label: string }[] = [
  { value: "US", label: "United States" },
  { value: "worldwide", label: "Worldwide" },
  { value: "GB", label: "United Kingdom" },
  { value: "CA", label: "Canada" },
  { value: "AU", label: "Australia" },
  { value: "IN", label: "India" },
  { value: "DE", label: "Germany" },
];

const currency = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const pct = (value: number | null | undefined) => value == null ? "—" : `${value > 0 ? "+" : ""}${Math.round(value)}%`;
type ProductReport = { product: ProductInsight; report: ResearchReport };
const SOURCE_STYLE: Record<EmergingSource, string> = {
  Google: "border-emerald-400/20 bg-emerald-400/10 text-emerald-300",
  Amazon: "border-amber-400/20 bg-amber-400/10 text-amber-200",
  TikTok: "border-rose-400/20 bg-rose-400/10 text-rose-200",
  Instagram: "border-indigo-400/20 bg-indigo-400/10 text-indigo-200",
};

export default function TrendsExplorerPage() {
  const { session, ready } = useRequireSession();
  const token = session?.accessToken;
  const [country, setCountry] = useState<ResearchLocation>(MARKET.code);
  const [products, setProducts] = useState<ProductInsight[]>([]);
  const [reports, setReports] = useState<ProductReport[]>([]);
  const [recentReports, setRecentReports] = useState<ResearchReportSummary[]>([]);
  const [discovery, setDiscovery] = useState<Discovery | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingSaved, setLoadingSaved] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || !token) return;
    let cancelled = false;
    setLoading(true);
    Promise.all([getPipelineInsights(token), listResearchReports(token).catch(() => []), getDiscovery(token).catch(() => null)])
      .then(([insights, saved, found]) => {
        if (cancelled) return;
        setProducts(insights.products);
        setRecentReports(saved);
        setDiscovery(found);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : "Could not load catalog trend signals. Check that the local API is running, then refresh.");
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [ready, token]);

  const productReports = useMemo(() => {
    if (!country) return [];
    return products.flatMap((product) => {
      const keyword = product.keyword?.trim();
      if (!keyword) return [];
      const summary = recentReports.find((item) => item.location === country && item.time_range === "past_12_months" && item.keywords.length === 1 && item.keywords[0].toLocaleLowerCase() === keyword.toLocaleLowerCase());
      return summary ? [{ product, summary }] : [];
    });
  }, [country, products, recentReports]);

  useEffect(() => {
    if (!token || productReports.length === 0) {
      setReports([]);
      setLoadingSaved(false);
      return;
    }
    let cancelled = false;
    setLoadingSaved(true);
    Promise.all(productReports.map(async ({ product, summary }) => ({ product, report: await getResearchReport(token, summary.id) })))
      .then((loaded) => { if (!cancelled) setReports(loaded); })
      .catch(() => { if (!cancelled) setReports([]); })
      .finally(() => { if (!cancelled) setLoadingSaved(false); });
    return () => { cancelled = true; };
  }, [token, country, productReports]);

  const runCountryRefresh = useCallback(async () => {
    if (!token) return;
    const targets = products.filter((product) => product.keyword?.trim()).slice(0, 10);
    if (!targets.length) {
      setNotice("Add products with search phrases and run catalog analysis before exploring market trends.");
      return;
    }
    setRefreshing(true);
    setError(null);
    setNotice(null);
    const loaded: ProductReport[] = [];
    const failures: string[] = [];
    // One keyword per report is required for Google Trends' related rising queries.
    for (const product of targets) {
      try {
        const report = await createResearchReport(token, { keywords: [product.keyword!.trim()], location: country, time_range: "past_12_months" });
        loaded.push({ product, report });
      } catch (err) {
        failures.push(err instanceof ApiError ? `${product.name}: ${err.message}` : `${product.name}: request failed`);
        if (err instanceof ApiError && err.status === 429) break;
      }
    }
    setReports(loaded);
    setRecentReports((current) => {
      const next = [...current];
      for (const { report } of loaded) {
        if (!next.some((item) => item.id === report.id)) next.unshift(report);
      }
      return next;
    });
    if (failures.length) setNotice(`${loaded.length} product reports loaded. ${failures[0]}${failures.length > 1 ? ` (${failures.length - 1} more could not load.)` : ""}`);
    else setNotice(`Market signals updated for ${loaded.length} catalog products in ${COUNTRIES.find((item) => item.value === country)?.label ?? country}.`);
    setRefreshing(false);
  }, [token, products, country]);

  const countryRows = useMemo(() => {
    if (country === MARKET.code) {
      return products.map((product) => ({
        product,
        interest: product.market?.score ?? null,
        change: momentumPercent(product.market?.momentum_4w),
        level: searchLevel(product.market?.curve),
        direction: product.market?.direction ?? null,
        updatedAt: product.market?.fetched_at ?? null,
      }));
    }
    return reports.map(({ product, report }) => {
      const summary = report.report.summary.find((item) => item.keyword.toLocaleLowerCase() === product.keyword?.toLocaleLowerCase()) ?? report.report.summary[0];
      return { product, interest: summary?.latest ?? null, change: summary?.change_pct ?? null, level: null, direction: summary?.direction ?? null, updatedAt: report.created_at };
    });
  }, [country, products, reports]);

  const rankedProducts = useMemo(() => countryRows
    .filter((row) => row.interest !== null || row.product.social?.reach.views_per_day != null)
    .sort((a, b) => Number(isLowVolume(a.level)) - Number(isLowVolume(b.level)) || (b.change ?? -Infinity) - (a.change ?? -Infinity) || (b.interest ?? 0) - (a.interest ?? 0))
    .slice(0, 6), [countryRows]);

  const emergingQueries = useMemo(() => {
    const items = reports.flatMap(({ product, report }) => {
      const related = report.report.related_queries?.rising ?? [];
      return related.map((item) => ({ ...item, product: product.name, keyword: product.keyword ?? product.name }));
    });
    const seen = new Set<string>();
    return items.filter((item) => {
      const key = item.name.toLocaleLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }).sort((a, b) => b.value - a.value).slice(0, 12);
  }, [reports]);

  const countryLabel = COUNTRIES.find((item) => item.value === country)?.label ?? country;
  const emerging = useMemo(() => emergingItems({
    rising: emergingQueries, phrases: discovery?.phrases ?? [], products, countryLabel, home: country === MARKET.code,
  }).slice(0, 12), [emergingQueries, discovery, products, countryLabel, country]);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-7 animate-fade-in pb-12">
        <section className="relative overflow-hidden rounded-3xl border border-teal-400/20 bg-gradient-to-br from-teal-500/[0.12] via-slate-950 to-indigo-500/[0.10] p-5 sm:p-8">
          <div className="pointer-events-none absolute -right-12 -top-24 h-64 w-64 rounded-full bg-teal-400/[0.08] blur-3xl" />
          <div className="relative flex flex-col justify-between gap-6 lg:flex-row lg:items-end">
            <div className="max-w-2xl">
              <div className="mb-2 flex items-center gap-2 text-xs font-mono uppercase tracking-[0.18em] text-teal-300"><Radio className="h-4 w-4" /> Market pulse</div>
              <h1 className="text-3xl font-extrabold tracking-tight text-white sm:text-4xl">How searches are moving around your catalog</h1>
              <p className="mt-2 text-sm leading-6 text-white/60">Discover rising search behavior around the products you already sell, then spot the adjacent ideas gaining attention.</p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <label className="flex items-center gap-2 rounded-xl border border-white/10 bg-black/20 px-3 py-2.5 text-sm text-white">
                <Globe2 className="h-4 w-4 text-teal-300" />
                <span className="sr-only">Trend country</span>
                <select value={country} onChange={(event) => { setCountry(event.target.value as ResearchLocation); setNotice(null); }} className="bg-transparent outline-none">
                  {COUNTRIES.map((item) => <option key={item.value} value={item.value} className="bg-slate-900">{item.label}</option>)}
                </select>
              </label>
              <button type="button" onClick={runCountryRefresh} disabled={loading || refreshing || products.length === 0} className="inline-flex items-center gap-2 rounded-xl bg-teal-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-teal-300 disabled:cursor-not-allowed disabled:opacity-50">
                {refreshing ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
                {refreshing ? "Checking market…" : `Explore ${COUNTRIES.find((item) => item.value === country)?.label ?? country}`}
              </button>
            </div>
          </div>
          <div className="relative mt-6 flex flex-wrap gap-x-5 gap-y-2 border-t border-white/[0.08] pt-4 text-xs text-white/45">
            <span><span className="text-teal-300">Search trend</span> = Google Trends interest and 4-week change</span>
            <span><span className="text-indigo-300">Social momentum</span> = observed weekly hashtag-post growth</span>
            <span>Social audience location is not available in the current source data.</span>
          </div>
        </section>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
        {notice && <GlassCard className="p-4 text-sm text-white/70">{notice}</GlassCard>}

        <section className="space-y-3">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-white/40"><TrendingUp className="h-3.5 w-3.5 text-teal-300" /> Search movement in your catalog</div>
              <p className="mt-1 text-sm text-white/50">Ranked by search momentum, with social signals shown separately.</p>
            </div>
            <Link href="/catalog" className="inline-flex items-center gap-1 text-xs text-teal-300 hover:text-teal-200">Open product catalog <ArrowRight className="h-3.5 w-3.5" /></Link>
          </div>
          {loading || (country !== MARKET.code && loadingSaved) ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="h-40 animate-pulse rounded-2xl border border-white/[0.06] bg-white/[0.03]" />)}</div>
          ) : rankedProducts.length ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {rankedProducts.map(({ product, interest, change, level }) => {
                const { reach, growth } = socialLines(product.social);
                const low = isLowVolume(level);
                const isUp = (change ?? 0) > 0;
                const isDown = (change ?? 0) < 0;
                return <GlassCard key={product.product_id} className="group p-4 transition hover:border-teal-400/20 hover:bg-white/[0.04]">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0"><div className="truncate text-base font-semibold text-white">{product.name}</div><div className="mt-1 truncate text-xs text-white/40">Search: “{product.keyword || product.name}”</div></div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      {low ? <div className="rounded-full bg-white/[0.06] px-2 py-1 text-xs font-medium text-white/55">Low volume</div> : <div className={`flex items-center gap-1 rounded-full px-2 py-1 text-xs font-medium ${isUp ? "bg-emerald-400/10 text-emerald-300" : isDown ? "bg-rose-400/10 text-rose-300" : "bg-white/[0.06] text-white/55"}`}>
                        {isUp ? <ArrowUpRight className="h-3.5 w-3.5" /> : isDown ? <ArrowDownRight className="h-3.5 w-3.5" /> : <span className="h-1.5 w-1.5 rounded-full bg-current" />}{pct(change)}
                      </div>}
                      <div className="text-[10px] text-white/35">{low ? "too few searches" : country === MARKET.code ? "vs previous 4 weeks" : "vs earlier period"}</div>
                    </div>
                  </div>
                  <div className="mt-5 flex items-end justify-between gap-2">
                    <div><div className="text-3xl font-bold tracking-tight text-white">{low ? "—" : interest ?? "—"}<span className="ml-1 text-sm font-normal text-white/35">/100</span></div><div className="mt-1 text-[11px] text-white/40">{low ? `Too few searches to call a trend (averages ${Math.round(level ?? 0)}/100)` : country === MARKET.code ? "Search momentum (50 = flat)" : `${COUNTRIES.find((item) => item.value === country)?.label} search interest`}</div></div>
                    <div className="text-right text-xs">{reach == null && !growth ? <div className="text-white/40">No social data yet</div> : <><div className="text-white/65">{reach == null ? "Social reach —" : `${currency.format(reach)} views/day`}</div><div className="mt-1 text-white/40">{!growth ? "Social growth —" : `${growth[0].replaceAll("_", " ")} posts ${pct(growth[1])} / week`}</div></>}</div>
                  </div>
                </GlassCard>;
              })}
            </div>
          ) : (
            <GlassCard className="p-6 text-sm text-white/55">
              {country === MARKET.code ? "No catalog products have search or social signals yet. Run catalog analysis to collect the first readings." : `No ${COUNTRIES.find((item) => item.value === country)?.label} reports are saved yet. Explore this market to collect country-specific search signals.`}
            </GlassCard>
          )}
        </section>

        <section className="space-y-3">
          <div className="flex items-end justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-white/40"><Sparkles className="h-3.5 w-3.5 text-indigo-300" /> Emerging around your products</div>
              <p className="mt-1 text-sm text-white/50">What is growing next to your products: rising Google searches, Amazon listings selling more, and hashtags with more posts. Each shows the measurement it rests on.</p>
            </div>
            <Link href="/research" className="hidden items-center gap-1 text-xs text-white/45 hover:text-white sm:inline-flex">Market research <ArrowRight className="h-3.5 w-3.5" /></Link>
          </div>
          {emerging.length ? (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {emerging.map((item) => <GlassCard key={item.key} className="flex flex-col p-4">
                <div className="flex items-start justify-between gap-3"><div className="line-clamp-2 font-semibold leading-5 text-white" title={item.title}>{item.url ? <a href={item.url} target="_blank" rel="noopener noreferrer" className="hover:text-teal-200">{item.title}</a> : item.title}</div><span className={`shrink-0 rounded-full border px-2 py-1 text-[10px] font-mono uppercase ${SOURCE_STYLE[item.source]}`}>{item.source}</span></div>
                <p className="mt-2 text-xs leading-5 text-white/65">{item.evidence}</p>
                <div className="mt-auto truncate border-t border-white/[0.06] pt-3 text-xs text-white/40">Related to {item.related}</div>
              </GlassCard>)}
            </div>
          ) : (
            <GlassCard className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between">
              <p className="max-w-2xl text-sm leading-6 text-white/55">{reports.length ? "Nothing is growing around these phrases yet: no rising Google searches, no Amazon listing selling more and no hashtag with more posts." : `Run an exploration to collect rising searches for up to ${Math.min(products.filter((item) => item.keyword?.trim()).length, 10)} catalog phrases in ${COUNTRIES.find((item) => item.value === country)?.label ?? country}.`}</p>
              <button type="button" onClick={runCountryRefresh} disabled={loading || refreshing || products.length === 0} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl border border-indigo-300/20 bg-indigo-400/10 px-3.5 py-2.5 text-xs font-medium text-indigo-200 hover:bg-indigo-400/15 disabled:opacity-50">
                {refreshing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />} Explore rising searches
              </button>
            </GlassCard>
          )}
        </section>

        <p className="text-[11px] leading-5 text-white/35">Search data is Google Trends relative interest (0–100), not sales volume. Social reach and hashtag growth are separate observed signals; they are not a blended virality score. A refresh can create up to {Math.min(products.filter((item) => item.keyword?.trim()).length, 10)} research reports at $0.011 each; existing reports are reused from the 24-hour cache.</p>
      </div>
    </AppShell>
  );
}
