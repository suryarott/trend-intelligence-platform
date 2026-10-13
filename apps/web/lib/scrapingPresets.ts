/**
 * Ready-made "what to keep" settings for pages that are scraped often, so nobody has to write CSS selectors on the Scraping screen.
 * Each is the selector set that was run against the live site (Amazon, 2026-10-11; the same selectors as the scraping tool in
 * apps/scraping-engine/webapp/presets.py). Sites change their markup: when a preset starts returning empty rows, fix it here.
 *
 * Amazon is fetched here with these selectors. Walmart and Target draw their product cards with JavaScript and need a browser, which
 * the scraping service does not have, so they are read through Apify instead (paid, per product): their presets name a `source`, keep
 * a fixed set of columns, and have no selectors (apps/scraping-service/app/apify.py).
 */

import type { ScrapeTarget } from "@/lib/scraping";

export interface ScrapePreset {
  id: string;
  label: string;
  hint: string;
  description: string;
  /** Seconds between two pages of the same site: Amazon blocks quick repeats. Not used by a paid source. */
  delaySeconds?: number;
  /** The columns it keeps, shown to the person; for a selector preset they are the selectors' names. */
  columns?: string[];
  /** Said out loud when reading costs money. */
  paid?: string;
  target: ScrapeTarget;
}

export const SCRAPE_PRESETS: ScrapePreset[] = [
  {
    id: "amazon-search",
    label: "Amazon search results",
    hint: "A list of products",
    description: "Every product on an Amazon search page. Give it Amazon search addresses, or keywords (they are searched on amazon.com).",
    delaySeconds: 5,
    target: {
      url_template: "https://www.amazon.com/s?k={keyword}",
      row_selector: 'div[data-component-type="s-search-result"]',
      selectors: {
        asin: "::attr(data-asin)",
        title: "h2 span::text",
        price: ".a-price .a-offscreen::text",
        rating: ".a-icon-alt::text",
        reviews: "a[href*='customerReviews'] span::text",
        image: "img.s-image::attr(src)",
      },
    },
  },
  {
    id: "amazon-product",
    label: "Amazon product page",
    hint: "One product",
    description: "The title, price and rating of one Amazon product page. Give it product addresses (amazon.com/dp/...) or a file with a url column.",
    delaySeconds: 5,
    target: {
      selectors: {
        title: "#productTitle::text",
        price: "#corePrice_feature_div .a-offscreen::text",
        rating: "#acrPopover .a-icon-alt::text",
        rating_count: "#acrCustomerReviewText::text",
      },
    },
  },
  {
    id: "walmart",
    label: "Walmart products",
    hint: "Paid · search words or search pages",
    description:
      "Products from Walmart searches. Give it keywords, Walmart search addresses (walmart.com/search?q=...) or product pages (walmart.com/ip/...). Category pages (walmart.com/shop/...) are not supported.",
    paid: "Paid, through Apify: about 20 cents for a page of 40 products (half a cent a product).",
    columns: ["id", "name", "brand", "price", "was_price", "savings", "on_sale", "rating", "reviews", "seller", "flag", "in_stock", "sponsored", "image", "product_url"],
    target: { source: "walmart" },
  },
  {
    id: "target",
    label: "Target products",
    hint: "Paid · search, category or product pages",
    description:
      "Products from Target. Give it keywords, Target search addresses (target.com/s?searchTerm=...), category pages (target.com/c/...) or product pages (target.com/p/...).",
    paid: "Paid, through Apify: about 9 cents for 50 products (a fifth of a cent a product plus a cent a page).",
    columns: ["id", "title", "brand", "price", "regular_price", "on_sale", "availability", "rating", "reviews", "badges", "seller", "image", "product_url"],
    target: { source: "target" },
  },
];
