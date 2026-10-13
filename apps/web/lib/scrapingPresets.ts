/**
 * Ready-made "what to keep" settings for pages that are scraped often, so nobody has to write CSS selectors on the Scraping screen.
 * Each is the selector set that was run against the live site (Amazon, 2026-10-11; the same selectors as the scraping tool in
 * apps/scraping-engine/webapp/presets.py). Sites change their markup: when a preset starts returning empty rows, fix it here.
 *
 * Only pages a plain fetch can read are listed. Target and Walmart draw their product cards with JavaScript and need a browser,
 * which the scraping service does not have, so they are not offered.
 */

import type { ScrapeTarget } from "@/lib/scraping";

export interface ScrapePreset {
  id: string;
  label: string;
  hint: string;
  description: string;
  /** Seconds between two pages of the same site: Amazon blocks quick repeats. */
  delaySeconds: number;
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
];
