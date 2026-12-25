import type { AdminSource } from "@/lib/api";
import type { StatusVariant } from "@/components/StatusBadge";
import { formatRelativeTime } from "@/lib/utils";

/** Plain names and one-line purposes for the data sources, so the admin screen does not show code names. */
const SOURCE_INFO: Record<string, { label: string; purpose: string }> = {
  google_trends: { label: "Google Trends", purpose: "Search interest and rising searches for the clients' products" },
  dataforseo_keywords: { label: "Search volume", purpose: "Monthly search counts for trend keywords (DataForSEO)" },
  apify_reddit: { label: "Reddit", purpose: "Top posts, collected through Apify" },
  apify_instagram: { label: "Instagram", purpose: "Hashtag posts, collected through Apify" },
  apify_tiktok: { label: "TikTok", purpose: "Video samples, collected through Apify" },
  apify_x: { label: "X", purpose: "Posts, collected through Apify" },
  apify_youtube: { label: "YouTube", purpose: "Video search, collected through Apify" },
  apify_pinterest: { label: "Pinterest", purpose: "Pins, collected through Apify" },
  apify_threads: { label: "Threads", purpose: "Posts, collected through Apify" },
  scrape_generic_product: { label: "Product listings (our scraper)", purpose: "Price drops and stock-outs on the pages the team tracks" },
  scrape_amazon_charts: { label: "Amazon charts (our scraper)", purpose: "Rank climbs and new entries on Amazon New Releases" },
  scrape_youtube_search: { label: "YouTube (our scraper)", purpose: "This week's uploads for the tracked keywords" },
  scrape_pinterest_trends: { label: "Pinterest Trends (our scraper)", purpose: "Pinterest's top trending searches" },
  scrape_search: { label: "Shopping-site search (our scraper)", purpose: "Each keyword's results on Amazon, Walmart, eBay, Flipkart and other top sites" },
  scrape_amazon_products: { label: "Amazon best-seller pages (our scraper)", purpose: "Best Sellers Rank, bought in past month and MRP of each Best Sellers chart's top 10" },
  scrape_meta_ads: { label: "Meta ads (our scraper)", purpose: "Active Facebook and Instagram ads per keyword and the brands behind the top ones, free; a phrase with none skips the paid brand search" },
  scrape_social_profiles: { label: "Social accounts (our scraper)", purpose: "Followers, likes and posts of the YouTube and TikTok accounts the team tracks, daily" },
  scrape_site_bestsellers: { label: "Site best sellers (our scraper)", purpose: "Each department's best-selling list on Flipkart, Myntra, Snapdeal, Target and Best Buy, weekly" },
  seed_list_editorial: { label: "Editorial seed list", purpose: "Hand-picked trend observations kept in the app" },
  seed_list_industry_newsletter: { label: "Industry newsletter seed list", purpose: "Hand-picked newsletter trends kept in the app" },
};

export function sourceInfo(name: string): { label: string; purpose: string } {
  return (
    SOURCE_INFO[name] ?? {
      label: name.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase()),
      purpose: "",
    }
  );
}

export type SourceState = "collecting" | "waiting" | "failing" | "paused";

export interface SourceDescription {
  state: SourceState;
  label: string; // the one word on the badge
  variant: StatusVariant;
  line: string; // one plain sentence: what is happening and what it means
}

/** One clear state per source, derived from its raw flags. Failing outranks everything else a source can be;
 *  a paused source is never reported as failing, because nothing is being collected. */
export function describeSource(s: AdminSource): SourceDescription {
  if (!s.enabled) {
    return { state: "paused", label: "Paused", variant: "neutral", line: "Switched off. No data is being collected." };
  }
  const status = s.status.toUpperCase();
  if (s.consecutive_failures > 0 || status === "DOWN") {
    const times = s.consecutive_failures > 1 ? `${s.consecutive_failures} times in a row` : "on its last run";
    const last = s.last_success_at ? `Last good data ${formatRelativeTime(s.last_success_at)}.` : "It has never collected data.";
    return { state: "failing", label: "Failing", variant: "rose", line: `Failed ${times}. ${last}` };
  }
  if (!s.last_success_at || status === "STUB") {
    return {
      state: "waiting",
      label: "Waiting for data",
      variant: "amber",
      line: "Switched on, but no data has arrived yet. The first run is on its schedule.",
    };
  }
  return { state: "collecting", label: "Collecting", variant: "emerald", line: `Working. Last data ${formatRelativeTime(s.last_success_at)}.` };
}

/** "3 collecting · 1 failing · 7 paused", in the order an admin cares about (problems first). */
export function summarizeSources(sources: AdminSource[]): { state: SourceState; count: number }[] {
  const counts: Record<SourceState, number> = { failing: 0, waiting: 0, collecting: 0, paused: 0 };
  for (const s of sources) counts[describeSource(s).state] += 1;
  return (["failing", "waiting", "collecting", "paused"] as SourceState[]).map((state) => ({ state, count: counts[state] })).filter((c) => c.count > 0);
}

/** An error rate as stored (0 to 1) shown as a plain percentage; no sign. */
export function formatErrorRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || Number.isNaN(rate)) return "no runs yet";
  return `${Math.round(rate * 100)}%`;
}
