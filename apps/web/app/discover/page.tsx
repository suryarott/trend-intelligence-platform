"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { ProductImage } from "@/components/ProductImage";
import { ApiError, CreatorPost, CreatorProductLead, Discovery, followCreator, getCreatorDiscovery, getDiscovery, getViralProducts, unfollowCreator, ViralProduct } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { ArrowUpRight, Bookmark, BookmarkCheck, ExternalLink, Flame, Loader2, PackageSearch, Radio, ShoppingBag, Users, Video } from "lucide-react";

type Section = "products" | "creators" | "following";
const number = (value: number | null) => value == null ? "—" : new Intl.NumberFormat("en-US", { notation: value >= 1_000_000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(value);

export default function DiscoverPage() {
  const { session, ready } = useRequireSession();
  const token = session?.accessToken;
  const [section, setSection] = useState<Section>("products");
  const [data, setData] = useState<Discovery | null>(null);
  const [creators, setCreators] = useState<CreatorPost[]>([]);
  const [creatorProducts, setCreatorProducts] = useState<CreatorProductLead[]>([]);
  const [viral, setViral] = useState<ViralProduct[]>([]);
  const [viralTracked, setViralTracked] = useState(0);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const [discoveryResult, creatorResult, viralResult] = await Promise.allSettled([getDiscovery(token), getCreatorDiscovery(token), getViralProducts(token)]);
      if (viralResult.status === "fulfilled") {
        setViral(viralResult.value.products);
        setViralTracked(viralResult.value.tracked);
      }
      if (discoveryResult.status === "rejected") throw discoveryResult.reason;
      setData(discoveryResult.value);
      if (creatorResult.status === "fulfilled") {
        setCreators(creatorResult.value.creators);
        setCreatorProducts(creatorResult.value.product_leads);
      }
      else setError(creatorResult.reason instanceof ApiError ? `Creator feed: ${creatorResult.reason.message}` : "Creator feed is temporarily unavailable.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load product and creator discoveries. Try again.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { if (ready) void refresh(); }, [ready, refresh]);

  const toggleFollow = async (creator: CreatorPost) => {
    if (!token) return;
    const key = `${creator.platform}:${creator.creator_key}`;
    setWorking(key);
    setError(null);
    try {
      if (creator.followed) await unfollowCreator(token, creator);
      else await followCreator(token, creator);
      setCreators((current) => current.map((item) => item.platform === creator.platform && item.creator_key === creator.creator_key ? { ...item, followed: !creator.followed } : item));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update your creator watch list.");
    } finally {
      setWorking(null);
    }
  };

  const productLeads = useMemo(() => (data?.phrases ?? []).flatMap((phrase) => phrase.marketplace_products.map((product) => ({ product, phrase })))
    .sort((a, b) => (Number(b.product.best_seller) - Number(a.product.best_seller))
      || (Number(b.product.amazon_choice) - Number(a.product.amazon_choice))
      || ((b.product.bought_past_month ?? -1) - (a.product.bought_past_month ?? -1))
      || ((a.product.rank ?? Number.MAX_SAFE_INTEGER) - (b.product.rank ?? Number.MAX_SAFE_INTEGER)))
    .slice(0, 18), [data]);
  const risingIdeas = useMemo(() => (data?.phrases ?? []).flatMap((phrase) => phrase.searches
    .filter((search) => !search.in_catalogue && search.shares_words && search.new_words.length > 0)
    .map((search) => ({ search, phrase }))).slice(0, 12), [data]);
  const visibleCreators = useMemo(() => creators.filter((creator) => section !== "following" || creator.followed)
    .sort((a, b) => Number(b.followed) - Number(a.followed) || (b.followers ?? 0) - (a.followers ?? 0)), [creators, section]);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <section className="relative overflow-hidden rounded-3xl border border-indigo-400/20 bg-gradient-to-br from-indigo-500/[0.14] via-slate-950 to-teal-500/[0.10] p-5 sm:p-8">
          <div className="pointer-events-none absolute -right-12 -top-24 h-64 w-64 rounded-full bg-indigo-400/[0.10] blur-3xl" />
          <div className="relative max-w-3xl">
            <div className="mb-2 flex items-center gap-2 text-xs font-mono uppercase tracking-[0.18em] text-indigo-200"><PackageSearch className="h-4 w-4" /> Discover</div>
            <h1 className="text-3xl font-extrabold tracking-tight text-white sm:text-4xl">Find the next product worth a closer look</h1>
            <p className="mt-2 text-sm leading-6 text-white/60">Explore marketplace products and the creators already talking about the categories your customers buy in.</p>
          </div>
          <div className="relative mt-6 flex flex-wrap gap-2 border-t border-white/[0.08] pt-4">
            {([
              ["products", "Product leads", ShoppingBag],
              ["creators", "Creators", Users],
              ["following", "Your watch list", BookmarkCheck],
            ] as const).map(([id, label, Icon]) => <button key={id} type="button" aria-pressed={section === id} onClick={() => setSection(id)} className={`inline-flex items-center gap-2 rounded-full border px-3.5 py-2 text-xs transition ${section === id ? "border-indigo-300/30 bg-indigo-400/15 text-indigo-100" : "border-white/[0.08] bg-white/[0.03] text-white/55 hover:text-white"}`}><Icon className="h-3.5 w-3.5" />{label}</button>)}
          </div>
        </section>

        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-3 text-xs leading-5 text-white/45">
            We search public TikTok and YouTube posts using the 100 names in the supplied roster. The roster has no profile URLs, so TikTok keyword hits are not treated as verified roster creators; YouTube creator cards require the channel name to match the searched name. Follow saves a creator in your account. These searches do not fetch every post from a profile.
          </div>
          <button type="button" onClick={() => void refresh()} disabled={loading} className="inline-flex items-center gap-2 rounded-lg border border-white/[0.08] px-3 py-2 text-xs text-white/60 hover:text-white disabled:opacity-50">
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Radio className="h-3.5 w-3.5" />} Refresh
          </button>
        </div>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}

        {section === "products" && <div className="space-y-7">
          <section className="space-y-3">
            <div>
              <h2 className="flex items-center gap-2 text-lg font-bold text-white"><Flame className="h-4 w-4 text-orange-300" />Taking off: your products and ideas by measured attention</h2>
              <p className="mt-1 text-sm text-white/45">Ranked by the weekly growth in posts under each phrase’s hashtag, then by views a day of its newest videos. Amazon shows the listing whose monthly sales grew most. These are measurements, not a verdict: we have not yet checked them against what happened next.</p>
            </div>
            {loading ? <LoadingCards /> : viral.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{viral.slice(0, 12).map((item) => <ViralCard key={item.phrase} item={item} />)}</div> : <EmptyState>No social or sales readings yet for your {viralTracked} phrases. They appear once videos, hashtag counts or two Amazon snapshots have been collected for them.</EmptyState>}
          </section>

          <section className="space-y-3">
            <div>
              <h2 className="flex items-center gap-2 text-lg font-bold text-white"><ShoppingBag className="h-4 w-4 text-teal-300" />Products appearing in your catalog searches</h2>
              <p className="mt-1 text-sm text-white/45">Amazon US listings found for searches matched to your catalog. Best-seller labels and Amazon’s rounded monthly sales are source signals, not proof of profit or a recommendation to stock.</p>
            </div>
            {loading ? <LoadingCards /> : productLeads.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{productLeads.map(({ product, phrase }) => <GlassCard key={`${product.asin}-${phrase.phrase}`} className="p-4">
              <div className="flex items-start justify-between gap-3"><ProductImage src={product.image_url} category={null} alt="" contain className="h-14 w-14 shrink-0 rounded-lg" iconClassName="h-5 w-5" /><div className="min-w-0 flex-1"><div className="font-semibold leading-5 text-white">{product.title}</div><div className="mt-1 text-xs text-white/40">Matched search: {phrase.phrase}</div></div><div className="flex flex-wrap justify-end gap-1">{product.fast_seller && <span className="rounded-lg bg-teal-400/10 px-2 py-1 text-[10px] font-mono text-teal-200">FAST SELLER</span>}{product.best_seller && <span className="rounded-lg bg-amber-400/10 px-2 py-1 text-[10px] font-mono text-amber-200">BEST SELLER</span>}{product.amazon_choice && <span className="rounded-lg bg-indigo-400/10 px-2 py-1 text-[10px] font-mono text-indigo-200">AMAZON’S CHOICE</span>}</div></div>
              <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-white/[0.06] pt-3 text-xs text-white/55">{product.bought_past_month !== null && <span className="text-teal-200">{number(product.bought_past_month)} bought last month</span>}{product.rank !== null && <span>Search rank #{product.rank}</span>}{product.reviews !== null && <span>{number(product.reviews)} reviews</span>}{product.price !== null && <span>${product.price.toFixed(2)}</span>}<a href={product.url} target="_blank" rel="noopener noreferrer" className="ml-auto inline-flex items-center gap-1 text-white/65 hover:text-teal-200">View listing <ExternalLink className="h-3 w-3" /></a></div>
            </GlassCard>)}</div> : <EmptyState>
              No recent Amazon US search results are available for your {data?.tracked ?? 0} catalog {data?.tracked === 1 ? "search phrase" : "search phrases"}. Listings will appear after the marketplace collector has saved a snapshot. The stricter fast-seller badge requires at least 10 listings with both sales and review counts; other matched listings can still appear here without that badge.
            </EmptyState>}
          </section>

          <section className="space-y-3">
            <div><h2 className="flex items-center gap-2 text-lg font-bold text-white"><ArrowUpRight className="h-4 w-4 text-indigo-300" />Product ideas from rising searches</h2><p className="mt-1 text-sm text-white/45">New attributes shoppers are adding to searches for products like yours.</p></div>
            {loading ? <LoadingCards /> : risingIdeas.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{risingIdeas.map(({ search, phrase }) => <GlassCard key={`${phrase.phrase}-${search.query}`} className="p-4">
              <div className="text-base font-semibold text-white">{search.query}</div><div className="mt-1 text-xs text-white/40">Rising around “{phrase.phrase}”</div><div className="mt-4 flex items-center justify-between border-t border-white/[0.06] pt-3 text-xs"><span className="text-white/50">{search.days_seen} recent {search.days_seen === 1 ? "sighting" : "sightings"}</span><span className="font-mono text-teal-200">{search.growth_pct >= 5000 ? "Breakout" : `+${search.growth_pct.toLocaleString()}%`}</span></div>
            </GlassCard>)}</div> : <EmptyState>Rising product ideas appear here when shoppers add new attributes to searches around your product phrases.</EmptyState>}
          </section>
        </div>}

        {section === "creators" && <div className="space-y-3">
          <section className="space-y-3">
            <div><h2 className="flex items-center gap-2 text-lg font-bold text-white"><Video className="h-4 w-4 text-rose-300" />Products mentioned by creators</h2><p className="mt-1 text-sm text-white/45">Product phrases are extracted only after explicit review, use, purchase, or recommendation wording in a sampled post. Views are source-reported reach, not sales or a virality score.</p></div>
            {loading ? <LoadingCards /> : creatorProducts.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{creatorProducts.map((lead) => <CreatorProductCard key={lead.product_phrase} lead={lead} />)}</div> : <EmptyState>No creator product mentions have been captured yet. When a creator search finds a recent post with an explicit product mention, its phrase and source link will appear here.</EmptyState>}
          </section>
        </div>}

        {(section === "creators" || section === "following") && <section className="space-y-3">
          <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="flex items-center gap-2 text-lg font-bold text-white"><Users className="h-4 w-4 text-indigo-300" />{section === "following" ? "Creators you follow" : "Creators in your product niches"}</h2><p className="mt-1 text-sm text-white/45">Ranked by the largest audience reported in the sampled post. Post performance is shown as observed.</p></div><span className="text-xs text-white/35">TikTok · YouTube</span></div>
          {loading ? <LoadingCards /> : visibleCreators.length ? <div className="grid gap-3 lg:grid-cols-2">{visibleCreators.map((creator) => {
            const key = `${creator.platform}:${creator.creator_key}`;
            return <GlassCard key={key} className="p-4">
              <div className="flex items-start justify-between gap-3"><div className="flex min-w-0 items-start gap-3"><div className="rounded-xl border border-indigo-300/15 bg-indigo-400/10 p-2.5 text-indigo-200"><Users className="h-4 w-4" /></div><div className="min-w-0"><div className="truncate font-semibold text-white">{creator.creator}</div><div className="mt-1 flex flex-wrap gap-2 text-[11px] text-white/40"><span>{creator.platform}</span>{creator.niche && <span>· {creator.niche}</span>}</div></div></div><button type="button" disabled={working === key} onClick={() => void toggleFollow(creator)} className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition disabled:opacity-50 ${creator.followed ? "border-teal-300/20 bg-teal-400/10 text-teal-200" : "border-white/10 text-white/65 hover:border-indigo-300/30 hover:text-indigo-100"}`}>{working === key ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : creator.followed ? <BookmarkCheck className="h-3.5 w-3.5" /> : <Bookmark className="h-3.5 w-3.5" />}{creator.followed ? "Following" : "Follow"}</button></div>
              {creator.products.length > 0 && <div className="mt-3 text-xs text-white/45">Found around: <span className="text-white/70">{creator.products.join(", ")}</span></div>}
              {creator.posts_seen > 0 && <div className="mt-3 rounded-xl bg-black/20 p-3"><div className="flex items-center gap-2 text-[10px] font-mono uppercase tracking-wider text-white/40"><Video className="h-3 w-3" /> Recent sampled post</div><p className="mt-1 line-clamp-3 text-sm leading-5 text-white/80">{creator.post_text}</p><div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-white/40">{creator.followers !== null && <span>{number(creator.followers)} followers</span>}{creator.views !== null && <span>{number(creator.views)} views</span>}{creator.engagement !== null && <span>{number(creator.engagement)} interactions</span>}<span>{creator.posts_seen} posts seen</span></div></div>}
              <div className="mt-3 flex items-center justify-between gap-3 text-xs"><span className="text-white/35">{creator.seen_at ? `Collected ${new Date(creator.seen_at).toLocaleDateString()}` : creator.followed ? "Waiting for a matching post" : "Recent post found"}</span><div className="flex gap-3">{creator.profile_url && <a href={creator.profile_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-indigo-200 hover:text-white">Profile <ExternalLink className="h-3 w-3" /></a>}{creator.post_url && <a href={creator.post_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-white/60 hover:text-white">Post <ExternalLink className="h-3 w-3" /></a>}</div></div>
            </GlassCard>;
          })}</div> : <EmptyState>{section === "following" ? "Creators you save will stay in your watch list. New posts appear when later roster or product searches return matching creator accounts." : "No verified creator posts have been found yet. TikTok profile links are missing from the source roster, so unrelated keyword hits are intentionally excluded."}</EmptyState>}
        </section>}
      </div>
    </AppShell>
  );
}

function LoadingCards() {
  return <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="h-36 animate-pulse rounded-2xl border border-white/[0.06] bg-white/[0.03]" />)}</div>;
}

function EmptyState({ children }: { children: React.ReactNode }) {
  return <GlassCard className="p-6 text-sm leading-6 text-white/50">{children}</GlassCard>;
}

function CreatorProductCard({ lead }: { lead: CreatorProductLead }) {
  const evidence = lead.evidence[0];
  return <GlassCard className="p-4">
    <div className="flex items-start justify-between gap-3"><div className="font-semibold text-white">{lead.product_phrase}</div><span className="shrink-0 rounded-lg bg-rose-400/10 px-2 py-1 text-[10px] font-mono text-rose-200">{lead.mentions} {lead.mentions === 1 ? "mention" : "mentions"}</span></div>
    {evidence && <><p className="mt-3 line-clamp-3 text-sm leading-5 text-white/65">“{evidence.post_text}”</p><div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-white/[0.06] pt-3 text-[11px] text-white/40"><span>{evidence.creator} · {evidence.platform}</span>{evidence.views !== null && <span>{number(evidence.views)} views</span>}{evidence.seen_at && <span>Seen {new Date(evidence.seen_at).toLocaleDateString()}</span>}<a href={evidence.post_url} target="_blank" rel="noopener noreferrer" className="ml-auto inline-flex items-center gap-1 text-white/65 hover:text-teal-200">Evidence <ExternalLink className="h-3 w-3" /></a></div></>}
  </GlassCard>;
}

const PLATFORM: Record<string, string> = { tiktok: "TikTok", instagram: "Instagram" };

function ViralCard({ item }: { item: ViralProduct }) {
  const growth = Object.entries(item.social_growth_pct).sort((a, b) => b[1] - a[1]);
  const amazon = item.amazon;
  return <GlassCard className="p-4">
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0"><div className="font-semibold text-white">{item.phrase}</div><div className="mt-1 truncate text-xs text-white/40">{item.products.join(", ")}</div></div>
      <span className={`shrink-0 rounded-lg px-2 py-1 text-[10px] font-mono ${item.kind === "product" ? "bg-teal-400/10 text-teal-200" : "bg-amber-400/10 text-amber-200"}`}>{item.kind === "product" ? "YOU SELL IT" : "INDUSTRY IDEA"}</span>
    </div>
    <dl className="mt-4 space-y-2 border-t border-white/[0.06] pt-3 text-xs">
      <div className="flex justify-between gap-3"><dt className="text-white/45">Hashtag posts</dt><dd className="text-right text-white/80">{growth.length ? growth.map(([platform, pct]) => `${PLATFORM[platform] ?? platform} ${pct > 0 ? "+" : ""}${pct.toFixed(1)}% / week`).join(" · ") : item.next_count_on ? `second count due ${new Date(item.next_count_on).toLocaleDateString()}` : "not counted yet"}</dd></div>
      <div className="flex justify-between gap-3"><dt className="text-white/45">Video views a day</dt><dd className="text-right text-white/80">{item.views_per_day == null ? "no recent videos" : `${number(Math.round(item.views_per_day))}${item.reach_rank ? ` · ${item.reach_rank} of ${item.reach_of}` : ""}${item.vs_size ? ` · ${item.vs_size}× its size` : ""}`}</dd></div>
      <div className="flex justify-between gap-3"><dt className="text-white/45">Amazon</dt><dd className="min-w-0 text-right text-white/80">{amazon ? <a href={amazon.url} target="_blank" rel="noopener noreferrer" className="hover:text-teal-200">{number(amazon.bought_past_month)} bought last month, up from {number(amazon.bought_before)} <ExternalLink className="inline h-3 w-3" /></a> : "no listing selling more yet"}</dd></div>
    </dl>
  </GlassCard>;
}
