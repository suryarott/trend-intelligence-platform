/** What a "Search movement in your catalog" card prints, kept out of the page so it can be tested. */

/** The API stores the 4-week search change as a fraction (0.4 is +40%); the card prints percents, and printed the fraction as one: +40% showed as "+0%". */
export const momentumPercent = (fraction: number | null | undefined): number | null => (fraction == null ? null : fraction * 100);

type Social = { reach: { views_per_day: number | null }; momentum: { growth_pct: Record<string, number> } } | null | undefined;

/** The social reading of a product: its views a day, and the hashtag that grew most (name and weekly percent), each null when there is none. */
export function socialLines(social: Social): { reach: number | null; growth: [string, number] | null } {
  const growth = Object.entries(social?.momentum.growth_pct ?? {}).filter(([, value]) => Number.isFinite(value)).sort((a, b) => b[1] - a[1])[0];
  return { reach: social?.reach.views_per_day ?? null, growth: growth ?? null };
}

/** Below this average Google Trends interest (0-100) a change is noise: the engine floors the base of a change at 5 points, so a 2-point wobble
 *  already reads as +40%. 27% of the keywords on file are below it (20 of 73, 2026-10-13). */
export const LOW_SEARCH_LEVEL = 10;

/** The average search interest of the last 12 weeks of the curve (the same window as the engine's level_12w), null when there is no curve. */
export function searchLevel(curve: number[] | null | undefined): number | null {
  const recent = (curve ?? []).slice(-12);
  return recent.length ? recent.reduce((sum, value) => sum + value, 0) / recent.length : null;
}

/** True when there are too few searches to call a trend. A product with no reading is not "low volume": it has no reading. */
export const isLowVolume = (level: number | null | undefined): boolean => level != null && level < LOW_SEARCH_LEVEL;
