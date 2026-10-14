/** What a "Top trending in your catalog" card prints, kept out of the page so it can be tested. */

/** The API stores the 4-week search change as a fraction (0.4 is +40%); the card prints percents, and printed the fraction as one: +40% showed as "+0%". */
export const momentumPercent = (fraction: number | null | undefined): number | null => (fraction == null ? null : fraction * 100);

type Social = { reach: { views_per_day: number | null }; momentum: { growth_pct: Record<string, number> } } | null | undefined;

/** The social reading of a product: its views a day, and the hashtag that grew most (name and weekly percent), each null when there is none. */
export function socialLines(social: Social): { reach: number | null; growth: [string, number] | null } {
  const growth = Object.entries(social?.momentum.growth_pct ?? {}).filter(([, value]) => Number.isFinite(value)).sort((a, b) => b[1] - a[1])[0];
  return { reach: social?.reach.views_per_day ?? null, growth: growth ?? null };
}
