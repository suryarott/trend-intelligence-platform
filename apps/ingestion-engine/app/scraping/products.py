"""Structured product extraction — pluggable per target (ScrapeTarget.parser,
app/config.py), because there is no such thing as a truly generic "extract
price/name from any e-commerce page" parser that actually works: real
sites disagree on markup. Two real strategies, not a guess dressed up as
one:

- 'jsonld': parses schema.org Product markup out of <script type=
  "application/ld+json"> blocks. Real and broadly applicable — many
  production e-commerce sites embed this for their own SEO reasons — but
  it only finds something on sites that actually publish it (confirmed
  absent on books.toscrape.com while building this, which is exactly why
  the second parser below exists rather than this one being asked to
  cover everything).
- 'toscrape_books': a small, honestly-named, fixture-specific parser for
  books.toscrape.com's own real `article.product_pod` markup (verified
  directly against its live HTML while building this) — the shipped
  default target, not a stand-in for "how to scrape any bookstore."

Adding a real production target that has neither JSON-LD nor an existing
named parser here means writing a third one — that's expected, not a gap
this module pretends to close generically.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin

from selectolax.parser import HTMLParser

_CURRENCY_SYMBOLS = {"£": "GBP", "$": "USD", "€": "EUR"}


def extract_jsonld_products(html: str, page_url: str, category: str) -> list[dict]:
    tree = HTMLParser(html)
    products: list[dict] = []
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text())
        except (json.JSONDecodeError, TypeError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for candidate in candidates:
            if not isinstance(candidate, dict) or candidate.get("@type") != "Product":
                continue
            name = candidate.get("name")
            if not name:
                continue
            offers = candidate.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            image = candidate.get("image")
            if isinstance(image, list):
                image = image[0] if image else None
            products.append(
                {
                    "name": name,
                    "description": candidate.get("description"),
                    "price": offers.get("price"),
                    "currency": offers.get("priceCurrency"),
                    "category": category,
                    "product_url": candidate.get("url") or page_url,
                    "image_url": image,
                }
            )
    return products


def extract_toscrape_books(html: str, page_url: str, category: str) -> list[dict]:
    """books.toscrape.com's real listing markup: <article class=
    "product_pod"> containing an <h3><a title="..."> (full title — the
    visible link text is sometimes truncated with an ellipsis, the title
    attribute never is), a `p.price_color` ("£47.82"), and a thumbnail
    <img src>. No stock-keeping id is exposed on the listing page itself,
    so the resolved product_url doubles as external_id upstream."""
    tree = HTMLParser(html)
    products: list[dict] = []
    for pod in tree.css("article.product_pod"):
        link = pod.css_first("h3 a")
        if link is None:
            continue
        name = link.attributes.get("title") or link.text(strip=True)
        if not name:
            continue
        product_url = urljoin(page_url, link.attributes.get("href") or "")

        price_node = pod.css_first("p.price_color")
        price, currency = _parse_price(price_node.text(strip=True) if price_node else None)

        img_node = pod.css_first("img")
        image_url = urljoin(page_url, img_node.attributes.get("src")) if img_node is not None and img_node.attributes.get("src") else None

        products.append(
            {
                "name": name,
                "description": None,
                "price": price,
                "currency": currency,
                "category": category,
                "product_url": product_url,
                "image_url": image_url,
            }
        )
    return products


def _parse_price(text: str | None) -> tuple[float | None, str | None]:
    if not text:
        return None, None
    match = re.match(r"\s*([£$€])?\s*([\d.,]+)", text)
    if not match:
        return None, None
    symbol, amount = match.groups()
    try:
        price = float(amount.replace(",", ""))
    except ValueError:
        return None, None
    return price, _CURRENCY_SYMBOLS.get(symbol) if symbol else None


PARSERS = {
    "jsonld": extract_jsonld_products,
    "toscrape_books": extract_toscrape_books,
}
