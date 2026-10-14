/** "Emerging around your products" on the Trends page: what is growing around each product, from every source we have, each with one
 *  line of evidence. Sources are not comparable (a search percent is not a sales count), so each is ranked on its own and they take turns. */

export type EmergingSource = "Google" | "Amazon" | "TikTok" | "Instagram";
export type EmergingItem = { key: string; title: string; source: EmergingSource; related: string; evidence: string; url?: string };

type Rising = { name: string; value: number; product: string };
type Seller = { asin: string; title: string; bought_past_month: number; bought_before: number | null; url: string };
type Phrase = { phrase: string; products: string[]; fast_sellers: Seller[] };
type Product = { name: string; keyword: string | null; social: { momentum: { growth_pct: Record<string, number> } } | null };

const PLATFORM: Record<string, EmergingSource> = { tiktok: "TikTok", instagram: "Instagram" };
const n = (value: number) => value.toLocaleString("en-US");

export function emergingItems({ rising, phrases, products, countryLabel, amazon }: {
  rising: Rising[]; phrases: Phrase[]; products: Product[]; countryLabel: string; amazon: boolean;
}): EmergingItem[] {
  const google = [...rising].sort((a, b) => b.value - a.value).map((item): EmergingItem => ({
    key: `google-${item.name}`, title: item.name, source: "Google", related: item.product,
    evidence: item.value > 0 ? `Google Trends, ${countryLabel}: searches up ${n(item.value)}% on the earlier period` : `Google Trends, ${countryLabel}: a breakout search (over 5,000%)`,
  }));

  const sellers = amazon ? phrases.flatMap((phrase) => phrase.fast_sellers
    .filter((s) => s.bought_before && s.bought_past_month > s.bought_before)
    .map((s) => ({ s, phrase, growth: s.bought_past_month / (s.bought_before as number) }))) : [];
  const amazonItems = sellers.sort((a, b) => b.growth - a.growth).map(({ s, phrase }): EmergingItem => ({
    key: `amazon-${s.asin}`, title: s.title, source: "Amazon", related: phrase.products.join(", "), url: s.url,
    evidence: `Amazon US: ${n(s.bought_past_month)} bought last month, up from ${n(s.bought_before as number)} at least 5 days earlier`,
  }));

  const social = products.flatMap((p) => Object.entries(p.social?.momentum.growth_pct ?? {})
    .filter(([platform, pct]) => PLATFORM[platform] && pct > 0)
    .map(([platform, pct]) => ({ p, platform, pct })));
  const socialItems = social.sort((a, b) => b.pct - a.pct).map(({ p, platform, pct }): EmergingItem => ({
    key: `social-${platform}-${p.name}`, title: p.keyword || p.name, source: PLATFORM[platform], related: p.name,
    evidence: `${PLATFORM[platform]}: posts under its hashtag up ${pct.toFixed(1)}% in a week`,
  }));

  // Take turns, so one source's long list cannot push the others off the page.
  const lists = [google, amazonItems, socialItems];
  const out: EmergingItem[] = [];
  for (let i = 0; lists.some((list) => i < list.length); i++) {
    for (const list of lists) if (i < list.length) out.push(list[i]);
  }
  return out;
}
