/** "Emerging around your products" on the Trends page: what is growing around each product, from every source we have, each with one
 *  line of evidence. Sources are not comparable (a search percent is not a sales count), so each is ranked on its own and they take turns. */

import { count } from "@/lib/utils";
import { MARKET } from "@/lib/market";

export type EmergingSource = "Google" | "Amazon" | "TikTok" | "Instagram";
export type EmergingItem = {
  key: string; title: string; source: EmergingSource; related: string; evidence: string; url?: string;
  growth?: number; // Google and social: the percent rise (Google's breakouts carry BREAKOUT_PCT)
  image?: string | null; before?: number; after?: number; // Amazon: the listing's picture and units bought a month, earlier and now
};
export const BREAKOUT_PCT = 5000; // Google labels a rise above this "Breakout" and gives no exact figure

type Rising = { name: string; value: number; product: string };
type Seller = { asin: string; title: string; bought_past_month: number; bought_before: number | null; url: string; image_url?: string | null };
type Search = { query: string; growth_pct: number; days_seen: number; new_words: string[]; in_catalogue: boolean; shares_words: boolean };
type Phrase = { phrase: string; products: string[]; fast_sellers: Seller[]; searches?: Search[] };
type Product = { name: string; keyword: string | null; social: { momentum: { growth_pct: Record<string, number> } } | null };

const PLATFORM: Record<string, EmergingSource> = { tiktok: "TikTok", instagram: "Instagram" };

/** `home`: the collectors' own sources (Amazon, and the daily rising searches under the client's phrases) apply: the chosen country is the market's. */
export function emergingGroups({ rising, phrases, products, countryLabel, home }: {
  rising: Rising[]; phrases: Phrase[]; products: Product[]; countryLabel: string; home: boolean;
}): { google: EmergingItem[]; amazon: EmergingItem[]; social: EmergingItem[] } {
  const fromCatalog = [...rising].sort((a, b) => b.value - a.value).map((item): EmergingItem => ({
    key: `google-${item.name}`, title: item.name, source: "Google", related: item.product, growth: item.value > 0 ? item.value : BREAKOUT_PCT,
    evidence: item.value > 0 ? `Google Trends, ${countryLabel}: searches up ${count(item.value)}% on the earlier period` : `Google Trends, ${countryLabel}: a breakout search (over 5,000%)`,
  }));
  // Rising searches that add something new to a phrase (not a brand, not already in the catalogue), as Discover used to list them.
  const seen = new Set(fromCatalog.map((item) => item.title.toLowerCase()));
  const fromPhrases = (home ? phrases.flatMap((phrase) => (phrase.searches ?? [])
    .filter((s) => !s.in_catalogue && s.shares_words && s.new_words.length > 0)
    .map((s) => ({ s, phrase }))) : [])
    .sort((a, b) => b.s.growth_pct - a.s.growth_pct)
    .filter(({ s }) => !seen.has(s.query.toLowerCase()) && seen.add(s.query.toLowerCase()))
    .map(({ s, phrase }): EmergingItem => ({
      key: `rising-${s.query}`, title: s.query, source: "Google", related: phrase.products.join(", ") || phrase.phrase, growth: Math.min(s.growth_pct, BREAKOUT_PCT),
      evidence: `Google, ${MARKET.country}: ${s.growth_pct >= 5000 ? "a breakout search (over 5,000%)" : `searches up ${count(s.growth_pct)}%`}, seen on ${s.days_seen} recent day${s.days_seen === 1 ? "" : "s"}`,
    }));
  const google = [...fromCatalog, ...fromPhrases];

  const sellers = home ? phrases.flatMap((phrase) => phrase.fast_sellers
    .filter((s) => s.bought_before && s.bought_past_month > s.bought_before)
    .map((s) => ({ s, phrase, growth: s.bought_past_month / (s.bought_before as number) }))) : [];
  const amazonItems = sellers.sort((a, b) => b.growth - a.growth).map(({ s, phrase }): EmergingItem => ({
    key: `amazon-${s.asin}`, title: s.title, source: "Amazon", related: phrase.products.join(", "), url: s.url,
    image: s.image_url ?? null, before: s.bought_before as number, after: s.bought_past_month,
    evidence: `${MARKET.amazon}: ${count(s.bought_past_month)} bought last month, up from ${count(s.bought_before as number)} at least 5 days earlier`,
  }));

  const social = products.flatMap((p) => Object.entries(p.social?.momentum.growth_pct ?? {})
    .filter(([platform, pct]) => PLATFORM[platform] && pct > 0)
    .map(([platform, pct]) => ({ p, platform, pct })));
  const socialItems = social.sort((a, b) => b.pct - a.pct).map(({ p, platform, pct }): EmergingItem => ({
    key: `social-${platform}-${p.name}`, title: p.keyword || p.name, source: PLATFORM[platform], related: p.name, growth: pct,
    evidence: `${PLATFORM[platform]}: posts under its hashtag up ${pct.toFixed(1)}% in a week`,
  }));

  return { google, amazon: amazonItems, social: socialItems };
}

/** Every source in one list. Sources are not comparable, so each keeps its own order and they take turns. */
export function emergingItems(args: Parameters<typeof emergingGroups>[0]): EmergingItem[] {
  const { google, amazon, social } = emergingGroups(args);
  // Take turns, so one source's long list cannot push the others off the page.
  const lists = [google, amazon, social];
  const out: EmergingItem[] = [];
  for (let i = 0; lists.some((list) => i < list.length); i++) {
    for (const list of lists) if (i < list.length) out.push(list[i]);
  }
  return out;
}
