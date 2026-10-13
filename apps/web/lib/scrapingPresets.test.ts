import { describe, expect, it } from "vitest";
import { SCRAPE_PRESETS } from "@/lib/scrapingPresets";

const NAME = /^[A-Za-z][A-Za-z0-9_]{0,39}$/;
/** The part of a Scrapling selector the browser's own CSS engine can read: "h2 span::text" -> "h2 span". */
const plain = (css: string) => css.replace(/::(text|attr\([^)]*\))$/, "").trim() || "*";

describe("scraping presets", () => {
  it("have distinct ids and labels, a description, and (when fetched here) a pause of at least the service's 2 seconds", () => {
    expect(new Set(SCRAPE_PRESETS.map((p) => p.id)).size).toBe(SCRAPE_PRESETS.length);
    expect(new Set(SCRAPE_PRESETS.map((p) => p.label)).size).toBe(SCRAPE_PRESETS.length);
    for (const p of SCRAPE_PRESETS) {
      expect(p.description.length).toBeGreaterThan(20);
      if (p.target.source) expect(p.delaySeconds).toBeUndefined(); // a paid source has no pauses of ours
      else expect(p.delaySeconds).toBeGreaterThanOrEqual(2);
    }
  });

  it("only use field names and counts the scraping service accepts", () => {
    for (const p of SCRAPE_PRESETS) {
      const names = p.columns ?? Object.keys(p.target.selectors ?? {});
      expect(names.length).toBeGreaterThan(0);
      expect(names.length).toBeLessThanOrEqual(20);
      expect(new Set(names).size).toBe(names.length);
      for (const name of names) expect(name).toMatch(NAME);
    }
  });

  it("a paid source names Walmart or Target and nothing else: the service refuses selectors, a row selector or an address template with it", () => {
    const paid = SCRAPE_PRESETS.filter((p) => p.target.source);
    expect(paid.map((p) => p.target.source)).toEqual(["walmart", "target"]);
    for (const p of paid) {
      expect(p.target).toEqual({ source: p.target.source });
      expect(p.paid).toMatch(/Paid, through Apify/);
      expect(p.columns?.length).toBeGreaterThan(5);
    }
    for (const p of SCRAPE_PRESETS.filter((x) => !x.target.source)) expect(p.paid).toBeUndefined(); // only paid ones talk about money
  });

  it("hold selectors the CSS parser accepts (a typo here would break every job that uses the preset)", () => {
    const root = document.createElement("div");
    for (const p of SCRAPE_PRESETS) {
      const all = [p.target.row_selector, ...Object.values(p.target.selectors ?? {}).map((f) => (typeof f === "string" ? f : f.css))].filter(Boolean) as string[];
      for (const css of all) expect(() => root.querySelector(plain(css)), `${p.id}: ${css}`).not.toThrow();
    }
  });

  it("an address template, where there is one, has {keyword} in it", () => {
    for (const p of SCRAPE_PRESETS) if (p.target.url_template) expect(p.target.url_template).toContain("{keyword}");
  });
});
