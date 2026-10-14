"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { Sparkles, ChevronRight } from "lucide-react";
import { ACTION_STYLES, LIFECYCLE_STYLES, formatAction, formatNumber } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";
import { getDiscovery, getRelevantTrends, getYourProductsTrends, DiscoveryPhrase, ProductDemandTrend, RelevantTrend, ApiError } from "@/lib/api";
import { ProductDemandSection } from "@/components/ProductDemandSection";
import { noAdditionsNote, splitRelevantTrends } from "@/lib/relevantTrends";

const ACTION_OPTIONS = ["ALL", "ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"];

function MarketEvidence({ ideas, productNames, loaded }: { ideas: DiscoveryPhrase[]; productNames: string[]; loaded: boolean }) {
  const evidence = productNames.flatMap((name) => ideas.filter((idea) => idea.products.includes(name)));
  const rising = evidence.flatMap((idea) => idea.searches.slice(0, 1).map((search) => ({ phrase: idea.phrase, search }))).slice(0, 2);
  const sellers = evidence.flatMap((idea) => idea.fast_sellers.slice(0, 1).map((seller) => ({ phrase: idea.phrase, seller }))).slice(0, 2);
  const rating = evidence.find((idea) => idea.amazon_rating !== null)?.amazon_rating;

  return (
    <div className="mt-3 rounded-xl border border-white/[0.07] bg-white/[0.025] p-3">
      <p className="text-[10px] font-mono uppercase tracking-wider text-white/40">Demand evidence</p>
      {rising.length === 0 && sellers.length === 0 && rating == null ? (
        <p className="mt-1 text-[11px] text-white/45">{loaded ? "No related-search or marketplace snapshot is available for this idea yet. Open the trend to review its collected evidence." : "Loading related-search and marketplace evidence…"}</p>
      ) : (
        <div className="mt-2 space-y-1.5 text-[11px] text-white/60">
          {rising.map(({ phrase, search }) => (
            <p key={`${phrase}-${search.query}`}>Google related search: <span className="text-white/80">{search.query}</span> · {search.growth_pct >= 5000 ? "5,000%+ growth" : `${search.growth_pct.toLocaleString()}% growth`} · seen {search.days_seen} days</p>
          ))}
          {sellers.map(({ phrase, seller }) => (
            <p key={`${phrase}-${seller.asin}`}>Amazon listing: <span className="text-white/80">{seller.bought_past_month.toLocaleString()} bought last month</span> (rounded){seller.price != null ? ` · $${seller.price.toFixed(2)}` : ""}</p>
          ))}
          {rating != null && <p>Amazon listings average {rating.toFixed(1)}/5 stars.</p>}
          <p className="text-white/35">Demand and listing-price signals do not establish your profit; sourcing costs, fees, and margin still need checking.</p>
        </div>
      )}
    </div>
  );
}

function UnlinkedIdeaCard({ item, marketIdeas, marketIdeasLoaded }: { item: RelevantTrend; marketIdeas: DiscoveryPhrase[]; marketIdeasLoaded: boolean }) {
  const suggestedProducts = item.suggested_products ?? [];
  const lifecycleStyle = item.lifecycle_stage ? LIFECYCLE_STYLES[item.lifecycle_stage] || LIFECYCLE_STYLES.DORMANT : null;
  return (
    <GlassCard className="p-5 space-y-3">
      <div>
        <div className="flex items-center gap-2 flex-wrap">
          <p className="text-[10px] font-mono uppercase tracking-wider text-amber-200/70">Industry idea · not tied to your catalog</p>
          {lifecycleStyle && item.lifecycle_stage && (
            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-mono font-medium border ${lifecycleStyle.bg} ${lifecycleStyle.text} ${lifecycleStyle.border}`}>{item.lifecycle_stage}</span>
          )}
        </div>
        <h3 className="mt-1 text-sm font-semibold text-white">{suggestedProducts.join(", ")}</h3>
        <p className="mt-1 text-xs text-white/50">
          Demand seen in <Link href={`/trends/${item.trend_id}`} className="text-white/70 hover:text-teal-300">{item.trend_name}</Link> (trend strength {formatNumber(item.trend_strength)}/100). Nothing you sell links to it, so this is a lead to look into, not a recommendation.
        </p>
      </div>
      <MarketEvidence ideas={marketIdeas} productNames={suggestedProducts} loaded={marketIdeasLoaded} />
      <Link href={`/trends/${item.trend_id}`} className="inline-flex items-center gap-1 text-xs font-medium text-teal-400 hover:text-teal-300">
        Review trend evidence <ChevronRight className="h-3.5 w-3.5" />
      </Link>
    </GlassCard>
  );
}

function RecommendationCard({ item, expansion, marketIdeas = [], marketIdeasLoaded = false }: { item: RelevantTrend; expansion: boolean; marketIdeas?: DiscoveryPhrase[]; marketIdeasLoaded?: boolean }) {
  const actionStyle = ACTION_STYLES[item.action] || ACTION_STYLES.IGNORE;
  const matchedCatalogProducts = item.matched_catalog_products ?? [];
  const suggestedProducts = item.suggested_products ?? [];
  const lifecycleStyle = item.lifecycle_stage
    ? LIFECYCLE_STYLES[item.lifecycle_stage] || LIFECYCLE_STYLES.DORMANT
    : null;

  return (
    <GlassCard hoverEffect className="p-6 flex flex-col justify-between space-y-4">
      <div className="space-y-3">
        {expansion ? (
          <div className="rounded-xl border border-teal-500/20 bg-teal-500/[0.06] p-3">
            <p className="text-[10px] font-mono uppercase tracking-wider text-teal-300">Potential addition · not in your catalog</p>
            <p className="mt-1 text-sm font-semibold text-white">{suggestedProducts.join(", ")}</p>
            <p className="mt-2 text-[11px] text-white/45">Connected to catalog products: {matchedCatalogProducts.join(", ")}</p>
            <MarketEvidence ideas={marketIdeas} productNames={suggestedProducts} loaded={marketIdeasLoaded} />
          </div>
        ) : (
          <div className="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3">
            <p className="text-[10px] font-mono uppercase tracking-wider text-white/40">Trend match in your catalog</p>
            <p className="mt-1 text-sm font-semibold text-white">{matchedCatalogProducts.join(", ")}</p>
          </div>
        )}
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 flex-wrap">
              {item.trend_type?.length ? <span className="text-xs font-mono text-white/40 uppercase tracking-wider">{item.trend_type.join(", ")}</span> : null}
              {lifecycleStyle && item.lifecycle_stage && (
                <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-mono font-medium border ${lifecycleStyle.bg} ${lifecycleStyle.text} ${lifecycleStyle.border}`}>
                  {item.lifecycle_stage}
                </span>
              )}
            </div>
            <h3 className="text-lg font-bold text-white hover:text-teal-300 transition-colors">
              <Link href={`/trends/${item.trend_id}`}>{item.trend_name}</Link>
            </h3>
          </div>
          <span className={`text-xs font-mono font-bold px-2.5 py-1 rounded-full border shrink-0 ${actionStyle.bg} ${actionStyle.text} ${actionStyle.border}`}>
            {formatAction(item.action)}
          </span>
        </div>
        <StatusBadge label={formatAction(item.opportunity_status)} variant="indigo" size="sm" />
      </div>

      <div className="pt-4 border-t border-white/[0.06] flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-4 text-xs font-mono flex-wrap">
          <div><span className="text-white/40">Trend strength: </span><span className="font-bold text-white">{formatNumber(item.trend_strength)}/100</span></div>
          <div><span className="text-white/40">Catalog fit: </span><span className="font-bold text-white">{formatNumber(item.client_relevance)}/100</span></div>
          {item.opportunity !== null && <div><span className="text-white/40">Opportunity score: </span><span className="font-bold text-amber-400">{formatNumber(item.opportunity)}/100</span></div>}
          {item.confidence !== null && <div><span className="text-white/40">Confidence: </span><span className="font-bold text-emerald-400">{Math.round(item.confidence)}%</span></div>}
        </div>
        <Link
          href={`/opportunities/${item.opportunity_id}`}
          aria-label={`Open opportunity for ${item.trend_name}`}
          className="p-1.5 rounded-lg bg-white/[0.04] text-white/60 hover:text-teal-300 hover:bg-teal-500/20 transition-all"
        >
          <ChevronRight className="h-4 w-4" />
        </Link>
      </div>
    </GlassCard>
  );
}

export default function RelevantTrendsPage() {
  const { session, ready } = useRequireSession();

  const [items, setItems] = useState<RelevantTrend[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filterAction, setFilterAction] = useState<string>("ALL");
  const [productDemand, setProductDemand] = useState<ProductDemandTrend[]>([]);
  const [marketIdeas, setMarketIdeas] = useState<DiscoveryPhrase[]>([]);
  const [marketIdeasLoaded, setMarketIdeasLoaded] = useState(false);
  const { additions: expansionItems, catalog: catalogItems, ideas: unlinkedIdeaItems } = splitRelevantTrends(items);

  // The client's own products and where their Google search interest is heading. Independent of the filter below,
  // and a failure here must not hide the matched trends (it is a supplement), so it is best effort.
  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    getYourProductsTrends(session.accessToken)
      .then((data) => {
        if (!cancelled) setProductDemand(data);
      })
      .catch(() => undefined);
    getDiscovery(session.accessToken)
      .then((data) => {
        if (!cancelled) setMarketIdeas(data.phrases.filter((phrase) => phrase.kind === "idea"));
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) setMarketIdeasLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session]);

  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    getRelevantTrends(session.accessToken, {
      action: filterAction !== "ALL" ? filterAction : undefined,
    })
      .then((data) => {
        if (!cancelled) setItems(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load relevant trends.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session, filterAction]);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Sparkles className="h-3.5 w-3.5" />
              <span>CATALOG-BASED OPPORTUNITIES</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Product Opportunities
            </h1>
            <p className="text-xs text-white/50">
              See demand signals for products you sell and potential additions linked to products already in your catalog.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {ACTION_OPTIONS.map((act) => (
              <button
                key={act}
                onClick={() => setFilterAction(act)}
                className={`px-3 py-1.5 rounded-xl text-xs font-mono font-medium transition-all ${
                  filterAction === act
                    ? "bg-teal-500/20 text-teal-300 border border-teal-500/40 shadow-sm"
                    : "bg-white/[0.03] text-white/50 border border-white/[0.06] hover:text-white"
                }`}
              >
                {act === "ALL" ? "All Recommendations" : formatAction(act)}
              </button>
            ))}
          </div>
        </div>

        <ProductDemandSection items={productDemand} />

        {error ? (
          <GlassCard className="p-8 text-center">
            <p className="text-sm text-rose-400">{error}</p>
          </GlassCard>
        ) : loading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {Array.from({ length: 4 }).map((_, idx) => (
              <GlassCard key={idx} className="p-6 h-40 animate-pulse"><span /></GlassCard>
            ))}
          </div>
        ) : (
          <div className="space-y-8">
            <section className="space-y-3">
              <div>
                <h2 className="text-base font-semibold text-white">Potential products to add</h2>
                <p className="text-xs text-white/50">
                  Ideas appear only when a trend matches both an existing catalog product and a related product missing from your catalog. Opportunity scores summarize market fit and trend signals; they are not profit forecasts.
                </p>
              </div>
              {expansionItems.length === 0 ? (
                <GlassCard className="p-6 text-sm text-white/55">
                  {noAdditionsNote(unlinkedIdeaItems.length)}
                </GlassCard>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {expansionItems.map((item) => <RecommendationCard key={item.trend_id} item={item} expansion marketIdeas={marketIdeas} marketIdeasLoaded={marketIdeasLoaded} />)}
                </div>
              )}
            </section>

            {unlinkedIdeaItems.length > 0 && (
              <section className="space-y-3">
                <div>
                  <h2 className="text-base font-semibold text-white">Ideas in your industries</h2>
                  <p className="text-xs text-white/50">Products in your industries that people are searching for, strongest demand first. Nothing you sell links to them, so they are leads, not recommendations.</p>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {unlinkedIdeaItems.map((item) => <UnlinkedIdeaCard key={item.trend_id} item={item} marketIdeas={marketIdeas} marketIdeasLoaded={marketIdeasLoaded} />)}
                </div>
              </section>
            )}

            {catalogItems.length > 0 && (
              <section className="space-y-3">
                <div>
                  <h2 className="text-base font-semibold text-white">Trends affecting products you already sell</h2>
                  <p className="text-xs text-white/50">These are useful for monitoring demand, but they are not suggestions to add a new product.</p>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {catalogItems.map((item) => <RecommendationCard key={item.trend_id} item={item} expansion={false} />)}
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </AppShell>
  );
}
