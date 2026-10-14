/** How the Relevant Trends page sorts the trends the API sends into its three lists. */

type Item = { matched_catalog_products?: string[] | null; suggested_products?: string[] | null; trend_strength?: number | null };

/**
 * - additions: the trend matches something the client sells AND a product they do not (a recommendation to add it);
 * - catalog: it matches only what they sell (to watch, nothing to add);
 * - ideas: it matches only a product of their industries that nothing they sell links to (a lead, not a recommendation), strongest demand first.
 */
export function splitRelevantTrends<T extends Item>(items: T[]) {
  const sold = (item: T) => (item.matched_catalog_products?.length ?? 0) > 0;
  const idea = (item: T) => (item.suggested_products?.length ?? 0) > 0;
  return {
    additions: items.filter((item) => sold(item) && idea(item)),
    catalog: items.filter((item) => sold(item) && !idea(item)),
    ideas: items.filter((item) => !sold(item) && idea(item)).sort((a, b) => (b.trend_strength ?? 0) - (a.trend_strength ?? 0)),
  };
}

/** What the empty "Potential products to add" box says: it points to the ideas list only when there is one. */
export function noAdditionsNote(ideaCount: number): string {
  return ideaCount > 0
    ? "Nothing that connects to what you sell points to a product to add yet. The ideas below are demand in your industries that nothing you sell links to."
    : "No additions yet: no trend matches both something you sell and a product you do not.";
}
