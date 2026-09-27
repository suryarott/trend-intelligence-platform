"""Orchestrates one ScrapeTarget end to end: fetch -> extract -> the two
output shapes staged_ingestion on the apps/api side expects
(staged_raw_signals dicts, staged_products dicts).

Which fetch tier a target uses (plain httpx / Playwright) is either the
operator's explicit needs_js on the target, or — if left unset — the
Router Agent's call (router.py). A target the router finds behind real
bot-detection raises router.UnsupportedTargetError instead of routing
anywhere — this service has no anti-detect fetch tier (Botasaurus was
removed 2026-09-09; see router.py's own docstring) — and that error
propagates up to run_scrape()'s existing per-target failure isolation
(app/tasks.py) the same as any other target failure.

Two extraction paths, chosen by ScrapeTarget.parser:
- A name in app.scraping.products.PARSERS ('jsonld' / 'toscrape_books') —
  a product-listing page. Each product found becomes both a
  staged_products row AND a one-line staged_raw_signals mention (so a
  scraped product can cluster into a Trend the same way a Reddit post or
  a Google Trends rising query would), matching §12's per-mention model
  rather than one summary blob per page.
- Anything else (e.g. 'article', or simply unset) — treated as a text
  page: trafilatura pulls the actual article content out from under
  nav/ads/boilerplate, and _article_to_signal() below reduces that to a
  short title+snippet — see that function's own docstring for why (Tier 2
  compliance, docs/DATA_ACQUISITION_TIERS.md).
"""

from __future__ import annotations

import json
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
    needs_js = target.needs_js
    if needs_js is None:
        # Unset — the operator hasn't made a call for this target, so the
        # Router Agent gets to (see router.py's own docstring). May raise
        # UnsupportedTargetError — deliberately not caught here, so it
        # surfaces through run_scrape()'s existing per-target isolation
        # (app/tasks.py) exactly like any other target failure, not a
        # silent empty result indistinguishable from "ran fine, nothing
        # found."
        needs_js = await classify_target(target.url)

    html = await fetch_html(target.url, needs_js=needs_js)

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

    signal = _article_to_signal(html, target.url)
    return ([signal], []) if signal is not None else ([], [])


_SNIPPET_CHARS = 200  # a short signal, same "titles/captions, not full text" scale every other connector already uses — not a full article


def _article_to_signal(html: str, page_url: str) -> dict | None:
    """Title + a short snippet of the body — factual/structural extraction,
    not reproduction (docs/DATA_ACQUISITION_TIERS.md's Tier 2 rules:
    "extract structural parameters... avoid republishing full text").
    Previously this stored up to 2000 characters of the actual article
    body as raw_text, the one place in this service that looked more like
    republishing than extraction — every other connector (Reddit's post
    title, Amazon's/TikTok's one-line caption, Google Trends' synthesized
    sentence) already only ever stores a short, transformed snippet; this
    brings the article path in line with that instead of being the
    exception."""
    result_json = trafilatura.extract(html, url=page_url, with_metadata=True, output_format="json")
    if not result_json:
        return None
    data = json.loads(result_json)
    title = (data.get("title") or "").strip()
    body = (data.get("text") or "").strip()
    if not title and not body:
        return None

    snippet = body[:_SNIPPET_CHARS]
    if len(body) > _SNIPPET_CHARS:
        snippet += "…"

    if title and snippet:
        raw_text = f"\"{title}\" — {snippet}"
    else:
        raw_text = title or snippet

    today = datetime.now(timezone.utc).date().isoformat()
    return {
        "source": SOURCE_NAME,
        "external_id": f"article-{page_url}-{today}",
        "raw_text": raw_text[:500],  # hard ceiling regardless of title length — this is a snippet, not the page
        "url": page_url,
        "published_at": _article_date(data.get("date")),
        "collector": "web-scraper",
        # No page-view/engagement metric available from a scraped
        # article — left null rather than invented, same as any
        # source with no real volume number (RawSignal's own docstring).
        "engagement": None,
    }


def _article_date(value: str | None) -> datetime | None:
    """trafilatura's metadata date (YYYY-MM-DD) when the page states one."""
    try:
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc) if value else None
    except ValueError:
        return None


def _product_to_signal(product: dict) -> dict:
    price_note = f" (£{product['price']})" if product.get("price") and product.get("currency") == "GBP" else (
        f" ({product['currency']} {product['price']})" if product.get("price") else ""
    )
    return {
        "source": SOURCE_NAME,
        "external_id": product.get("product_url") or f"{product['category']}-{product['name']}",
        "raw_text": f"\"{product['name']}\" is listed in the {product['category']} category{price_note} (web scrape).",
        "url": product.get("product_url"),
        "collector": "web-scraper",
        # No bestseller-rank/review-count available from these targets —
        # left null rather than invented (same reasoning as the article
        # path above). A real production target with a genuine popularity
        # number should populate this for real.
        "engagement": None,
    }
