"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { KeywordsReport } from "@/components/KeywordsReport";
import { GlassCard } from "@/components/GlassCard";
import { isLowVolume, momentumPercent, searchLevel, socialLines } from "@/lib/marketCard";
import { MARKET } from "@/lib/market";
import { ApiError, createResearchReport, Discovery, getDiscovery, getPipelineInsights, getResearchReport, listResearchReports, ProductInsight, ResearchLocation, ResearchReport, ResearchReportSummary } from "@/lib/api";
import { emergingGroups } from "@/lib/emerging";
import { useRequireSession } from "@/lib/session";
import { ArrowRight, Globe2, Hash, KeyRound, Loader2, Radio, RefreshCw, Search, ShoppingBag, Sparkles, TrendingUp } from "lucide-react";
import { ProductImage } from "@/components/ProductImage";
import { GrowthBars, MoodChip, moodLine, moodOf, SearchCurve, SellerCard, SummaryTiles } from "@/components/TrendVisuals";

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
const CURVE_LABEL = "26 weeks"; // apps/api app/insights.py CURVE_WEEKS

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
    // the biggest movers either way first, so the summary's biggest riser and biggest drop are always on the page; low volume last
    .sort((a, b) => Number(isLowVolume(a.level)) - Number(isLowVolume(b.level)) || Math.abs(b.change ?? 0) - Math.abs(a.change ?? 0) || (b.interest ?? 0) - (a.interest ?? 0))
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

  const moods = countryRows.map((row) => ({ ...row, mood: moodOf(row.change, isLowVolume(row.level)) }));
  const tally = { rising: moods.filter((m) => m.mood === "rising").length, steady: moods.filter((m) => m.mood === "steady").length, falling: moods.filter((m) => m.mood === "falling").length };
  const read = tally.rising + tally.steady + tally.falling;
  const topRiser = moods.filter((m) => m.mood === "rising").sort((a, b) => (b.change ?? 0) - (a.change ?? 0))[0];
  const topFaller = moods.filter((m) => m.mood === "falling").sort((a, b) => (a.change ?? 0) - (b.change ?? 0))[0];
  const groups = emergingGroups({ rising: emergingQueries, phrases: discovery?.phrases ?? [], products, countryLabel, home: country === MARKET.code });
  const anyEmerging = groups.google.length + groups.amazon.length + groups.social.length > 0;
  const phraseCount = Math.min(products.filter((item) => item.keyword?.trim()).length, 10);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-7 animate-fade-in pb-12">
        <section className="relative overflow-hidden rounded-3xl border border-teal-400/20 bg-gradient-to-br from-teal-500/[0.12] via-slate-950 to-indigo-500/[0.10] p-5 sm:p-7">
          <div className="relative flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
            <div className="max-w-xl">
              <div className="mb-2 flex items-center gap-2 text-xs font-mono uppercase tracking-[0.18em] text-teal-300"><Radio className="h-4 w-4" /> Market pulse · last 4 weeks</div>
              <h1 className="text-2xl font-extrabold tracking-tight text-white sm:text-3xl">How searches for your products are moving</h1>
              <p className="mt-2 text-sm leading-6 text-white/65">
                {loading ? "Reading your catalog…" : read === 0 ? <>No search readings yet. Start the analysis on <Link href="/catalog" className="text-teal-300 hover:underline">Catalog</Link>.</> : (
                  <>
                    Searches for <strong className="text-white">{tally.rising} of your {read}</strong> products are rising.
                    {topRiser && <> Biggest riser: <strong className="text-emerald-300">{topRiser.product.name}</strong> ({pct(topRiser.change)}).</>}
                    {topFaller && <> Biggest drop: <strong className="text-rose-300">{topFaller.product.name}</strong> ({pct(topFaller.change)}).</>}
                  </>
                )}
              </p>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-2 rounded-xl border border-white/10 bg-black/20 px-3 py-2 text-sm text-white">
                  <Globe2 className="h-4 w-4 text-teal-300" />
                  <span className="sr-only">Trend country</span>
                  <select value={country} onChange={(event) => { setCountry(event.target.value as ResearchLocation); setNotice(null); }} className="bg-transparent outline-none">
                    {COUNTRIES.map((item) => <option key={item.value} value={item.value} className="bg-slate-900">{item.label}</option>)}
                  </select>
                </label>
                <button type="button" onClick={runCountryRefresh} disabled={loading || refreshing || products.length === 0} className="inline-flex items-center gap-2 rounded-xl bg-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-teal-300 disabled:cursor-not-allowed disabled:opacity-50">
                  {refreshing ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
                  {refreshing ? "Checking market…" : `Explore ${countryLabel}`}
                </button>
              </div>
            </div>
            {!loading && read > 0 && <div className="w-full lg:w-80"><SummaryTiles {...tally} /></div>}
          </div>
        </section>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
        {notice && <GlassCard className="p-4 text-sm text-white/70">{notice}</GlassCard>}

        <section className="space-y-3">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><TrendingUp className="h-4 w-4 text-teal-300" /> Your products</h2>
              <p className="mt-0.5 text-xs text-white/45">Google search interest over the last {CURVE_LABEL}. The bold end of each line is the last 4 weeks, which the change is measured on.</p>
            </div>
            <Link href="/catalog" className="inline-flex items-center gap-1 text-xs text-teal-300 hover:text-teal-200">Open product catalog <ArrowRight className="h-3.5 w-3.5" /></Link>
          </div>
          {loading || (country !== MARKET.code && loadingSaved) ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="h-44 animate-pulse rounded-2xl border border-white/[0.06] bg-white/[0.03]" />)}</div>
          ) : rankedProducts.length ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {rankedProducts.map(({ product, interest, change, level }) => {
                const { reach, growth } = socialLines(product.social);
                const mood = moodOf(change, isLowVolume(level));
                const curve = country === MARKET.code ? product.market?.curve ?? [] : [];
                return <GlassCard key={product.product_id} className="flex flex-col p-4 transition hover:border-teal-400/20">
                  <div className="flex items-start gap-3">
                    <ProductImage src={product.image_url} category={product.category} alt="" className="h-11 w-11 shrink-0 rounded-lg" iconClassName="h-5 w-5" />
                    <div className="min-w-0 flex-1">
                      <Link href={`/products/${product.product_id}`} className="block truncate text-sm font-semibold text-white hover:text-teal-200" title={product.name}>{product.name}</Link>
                      <div className="truncate text-[11px] text-white/40">“{product.keyword || product.name}”</div>
                    </div>
                    <MoodChip mood={mood} change={change} />
                  </div>
                  <div className="mt-3"><SearchCurve curve={curve} mood={mood} title={interest !== null ? `Search momentum ${Math.round(interest)}/100 (50 = flat)` : undefined} /></div>
                  <div className="mt-2 flex items-center justify-between gap-2 text-[11px]">
                    <span className="font-medium text-white/80">{moodLine(mood, change)}</span>
                    {curve.length > 1 && <span className="text-white/30">{curve.length} wk ago → now</span>}
                  </div>
                  <div className="mt-3 border-t border-white/[0.06] pt-2.5 text-[11px] text-white/50">
                    {reach == null && !growth ? "No social data yet" : (
                      <>
                        {reach != null && <span className="text-white/70">{currency.format(reach)} views a day</span>}
                        {reach != null && growth && " · "}
                        {growth && <span>{growth[0].replaceAll("_", " ")} posts <span className={growth[1] > 0 ? "text-emerald-300" : growth[1] < 0 ? "text-rose-300" : ""}>{pct(growth[1])}</span> a week</span>}
                      </>
                    )}
                  </div>
                </GlassCard>;
              })}
            </div>
          ) : (
            <GlassCard className="p-6 text-sm text-white/55">
              {country === MARKET.code ? <>No readings yet. Start the analysis on <Link href="/catalog" className="text-teal-300 hover:underline">Catalog</Link>.</> : `Nothing saved for ${countryLabel} yet. Click Explore ${countryLabel} above.`}
            </GlassCard>
          )}
        </section>

        <section className="space-y-3">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><Sparkles className="h-4 w-4 text-indigo-300" /> Growing next to your products</h2>
              <p className="mt-0.5 text-xs text-white/45">Three separate signals, each ranked on its own. They measure different things, so they are not added up.</p>
            </div>
            <Link href="/research" className="hidden items-center gap-1 text-xs text-white/45 hover:text-white sm:inline-flex">Market research <ArrowRight className="h-3.5 w-3.5" /></Link>
          </div>
          {anyEmerging ? (
            <div className="grid gap-3 lg:grid-cols-3">
              <GlassCard className="p-4">
                <SignalHeading icon={<Search className="h-4 w-4" />} title="Rising Google searches" note={`${countryLabel}, versus the period before`} className="text-emerald-300" />
                {groups.google.length ? <GrowthBars items={groups.google.slice(0, 8)} color="linear-gradient(90deg, rgba(52,211,153,0.5), #34d399)" /> : <EmptySignal>No rising searches next to your phrases yet.</EmptySignal>}
              </GlassCard>
              <GlassCard className="p-4">
                <SignalHeading icon={<ShoppingBag className="h-4 w-4" />} title="Selling faster on Amazon" note="units bought a month, earlier and now" className="text-amber-200" />
                {groups.amazon.length ? <div className="space-y-2">{groups.amazon.slice(0, 4).map((item) => <SellerCard key={item.key} item={item} />)}</div> : <EmptySignal>{country === MARKET.code ? "No listing next to your products is selling more than a few days ago." : `Amazon data is for ${MARKET.country} only.`}</EmptySignal>}
              </GlassCard>
              <GlassCard className="p-4">
                <SignalHeading icon={<Hash className="h-4 w-4" />} title="More social posts" note="posts under the hashtag, change in a week" className="text-indigo-300" />
                {groups.social.length ? <GrowthBars items={groups.social.slice(0, 8).map((i) => ({ ...i, title: `#${i.title.replaceAll(" ", "")} · ${i.source}` }))} color="linear-gradient(90deg, rgba(129,140,248,0.5), #818cf8)" /> : <EmptySignal>No hashtag next to your products grew this week.</EmptySignal>}
              </GlassCard>
            </div>
          ) : (
            <GlassCard className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between">
              <p className="max-w-2xl text-sm leading-6 text-white/55">{reports.length ? "Nothing is growing around these phrases yet: no rising Google searches, no Amazon listing selling more and no hashtag with more posts." : `Run an exploration to collect rising searches for up to ${phraseCount} catalog phrases in ${countryLabel}.`}</p>
              <button type="button" onClick={runCountryRefresh} disabled={loading || refreshing || products.length === 0} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl border border-indigo-300/20 bg-indigo-400/10 px-3.5 py-2.5 text-xs font-medium text-indigo-200 hover:bg-indigo-400/15 disabled:opacity-50">
                {refreshing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />} Explore rising searches
              </button>
            </GlassCard>
          )}
        </section>

        <section id="keywords" className="scroll-mt-6 space-y-3">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><KeyRound className="h-4 w-4 text-teal-300" /> Keywords</h2>
            <p className="mt-0.5 text-xs text-white/45">The keywords shoppers use for your products, their monthly searches, and listing copy built on them. Refreshed Mondays.</p>
          </div>
          {token && <KeywordsReport token={token} />}
        </section>

        <p className="text-[11px] leading-5 text-white/35">Search data is Google Trends relative interest (0–100), not sales volume; “Breakout” is Google’s label for a rise above 5,000%. Social reach and hashtag growth are separate observed signals, not a blended virality score; social audience location is not in the source data. A refresh can create up to {phraseCount} research reports at $0.011 each; existing reports are reused from the 24-hour cache.</p>
      </div>
    </AppShell>
  );
}

function SignalHeading({ icon, title, note, className }: { icon: React.ReactNode; title: string; note: string; className: string }) {
  return (
    <div className="mb-3">
      <h3 className={`flex items-center gap-2 text-sm font-semibold ${className}`}>{icon}{title}</h3>
      <p className="text-[10px] text-white/35">{note}</p>
    </div>
  );
}

function EmptySignal({ children }: { children: React.ReactNode }) {
  return <p className="py-6 text-center text-xs text-white/40">{children}</p>;
}
