"""Orchestrates one ScrapeTarget end to end: fetch -> extract -> the two
output shapes staged_ingestion on the apps/api side expects
(staged_raw_signals dicts, staged_products dicts).

Which fetch tier a target uses (plain httpx / Playwright / Botasaurus) is
either the operator's explicit needs_js/needs_antibot on the target, or —
if the operator left both unset — the Router Agent's call (router.py).

Two extraction paths, chosen by ScrapeTarget.parser:
- A name in app.scraping.products.PARSERS ('jsonld' / 'toscrape_books') —
  a product-listing page. Each product found becomes both a
  staged_products row AND a one-line staged_raw_signals mention (so a
  scraped product can cluster into a Trend the same way a Reddit post or
  a Google Trends rising query would), matching §12's per-mention model
  rather than one summary blob per page.
- Anything else (e.g. 'article', or simply unset) — treated as a text
  page: trafilatura pulls the actual article content out from under
  nav/ads/boilerplate (this is the "clean the scraped data" step for
  anything that isn't a structured product listing), and that becomes one
  staged_raw_signals row for the page.
"""

from __future__ import annotations

from datetime import datetime, timezone

import trafilatura

from app.config import ScrapeTarget
from app.scraping.fetch import fetch_html
from app.scraping.products import PARSERS
from app.scraping.router import classify as classify_target

SOURCE_NAME = "web_scraping"


async def run_target(target: ScrapeTarget) -> tuple[list[dict], list[dict]]:
    """Returns (raw_signal dicts, product dicts) — empty on any failure,
    isolated per-target the same way every other connector here isolates
    a failure to one keyword/subreddit rather than aborting the whole run."""
    needs_js, needs_antibot = target.needs_js, target.needs_antibot
    if needs_js is None and needs_antibot is None:
        # Neither set — the operator hasn't made a call for this target,
        # so the Router Agent gets to (see router.py's own docstring on
        # why setting either one explicitly opts a target out of this).
        needs_js, needs_antibot = await classify_target(target.url)

    if needs_antibot:
        # Imported here, not at module level, same "don't pay for what you
        # don't use" reasoning fetch.py already applies to Playwright:
        # Botasaurus needs a real Chrome binary on the image, which only
        # matters for the targets that actually route to needs_antibot.
        from app.scraping.antibot import fetch_html_antibot

        html = await fetch_html_antibot(target.url)
    else:
        html = await fetch_html(target.url, needs_js=bool(needs_js))

    parser = PARSERS.get(target.parser)
    if parser is not None:
        raw_products = parser(html, target.url, target.category)
        # The parsers return the product's own fields only (name/price/...)
        # — staged_products also needs `source`/`external_id` (db.py's
        # insert_products() INSERTs exactly the keys given; a bare product
        # dict without these two hit a real NOT NULL violation the first
        # time this ran for real against books.toscrape.com). The
        # product_url is a genuine stable identifier here, so it doubles
        # as external_id rather than inventing a separate one.
        products = [{**p, "source": SOURCE_NAME, "external_id": p.get("product_url")} for p in raw_products]
        signals = [_product_to_signal(p) for p in products]
        return signals, products

    text = trafilatura.extract(html, url=target.url)
    if not text:
        return [], []
    today = datetime.now(timezone.utc).date().isoformat()
    return [
        {
            "source": SOURCE_NAME,
            "external_id": f"article-{target.url}-{today}",
            "raw_text": text[:2000],  # RawSignal.raw_text has no hard cap, but a full article is not "one mention"
            # No page-view/engagement metric available from a scraped
            # article — left null rather than invented, same as any
            # source with no real volume number (RawSignal's own docstring).
            "engagement": None,
        }
    ], []


def _product_to_signal(product: dict) -> dict:
    price_note = f" (£{product['price']})" if product.get("price") and product.get("currency") == "GBP" else (
        f" ({product['currency']} {product['price']})" if product.get("price") else ""
    )
    return {
        "source": SOURCE_NAME,
        "external_id": product.get("product_url") or f"{product['category']}-{product['name']}",
        "raw_text": f"\"{product['name']}\" is listed in the {product['category']} category{price_note} (web scrape).",
        # No bestseller-rank/review-count available from these targets —
        # left null rather than invented (same reasoning as the article
        # path above). A real production target with a genuine popularity
        # number should populate this for real.
        "engagement": None,
    }
