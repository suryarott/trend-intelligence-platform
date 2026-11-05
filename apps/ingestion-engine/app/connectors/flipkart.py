"""Flipkart category listings for the India market (India version 1, docs/INDIA_RELEASE_PLAN.md): the top products of each client category page,
weekly, into marketplace_listing_snapshots (source 'collector').

Probed 2026-10-26/28: Flipkart's robots.txt allows category pages (`/<name>/pr?sid=...`) and product pages, and forbids search, reviews, sorted and
filtered lists, so only the default order of a category page is read. A plain fetch with a normal browser User-Agent returns the page with its own
state JSON (`window.__INITIAL_STATE__`), which carries each product's ID, title, brand, selling price, MRP, rating, rating count, stock and link: far
steadier than the page's scrambled class names. Sponsored cards (`adInfo`) are kept but labelled, so rank stays honest.

The data rules hold in code: no login or cookies; robots.txt read every run and a disallowed page never fetched; one request at a time, at least
FLIPKART_PAGE_GAP_SECONDS apart; short facts only (title at most 300 characters). A refused page (403/429/503, a bot page, or a page with no products)
is counted and left for the next run, never forced. Firecrawl (1 credit a page) is an optional fallback for a refused page when its key is set.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

MARKETPLACE, COUNTRY, BASE = "flipkart", "IN", "https://www.flipkart.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
           "Accept-Language": "en-IN,en;q=0.9"}
_STATE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\});\s*</script>", re.S)
_BOT = re.compile(r"captcha|access denied|are you a human|unusual traffic|request blocked", re.I)
REFUSED = {403, 429, 503}


@dataclass
class Result:
    rows: list[dict] = field(default_factory=list)
    read: list[str] = field(default_factory=list)  # category labels read
    failed: list[str] = field(default_factory=list)  # "label: reason"
    firecrawl_credits: int = 0
    lean_retries: int = 0  # pages read a second time because Flipkart served lean cards


def _money(value) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return amount if amount >= 0 else None


def _prices(pricing: dict) -> tuple[Decimal | None, Decimal | None, str]:
    """(price, MRP, currency). Flipkart sends two shapes (live 2026-10-28, an A/B test): finalPrice + mrp, or only a `prices` list where the
    struck-out entry is the MRP and the other the price paid."""
    final, mrp = (pricing.get("finalPrice") or {}), (pricing.get("mrp") or {})
    if final.get("value") is not None:
        return _money(final.get("value")), _money(mrp.get("value")), final.get("currency") or "INR"
    entries = [p for p in pricing.get("prices") or [] if isinstance(p, dict) and _money(p.get("value")) is not None]
    paid = [p for p in entries if not p.get("strikeOff")] or entries
    if not paid:
        return None, None, "INR"
    price_entry = min(paid, key=lambda p: _money(p["value"]))
    struck = [_money(p["value"]) for p in entries if p.get("strikeOff")]
    return _money(price_entry["value"]), (max(struck) if struck else None), price_entry.get("currency") or "INR"


def _image(media: dict | None) -> str | None:
    images = (media or {}).get("images") or []
    url = images[0].get("url") if images and isinstance(images[0], dict) else None
    return url.replace("{@width}", "416").replace("{@height}", "416").replace("{@quality}", "70") if url else None


def parse_listing(html: str, query: str, captured_on: date) -> list[dict]:
    """The products of a Flipkart category page, in page order, from its state JSON: [] when the page has none (or no state)."""
    match = _STATE.search(html or "")
    if not match:
        return []
    try:
        widgets = json.loads(match.group(1))["pageDataV4"]["page"]["data"]
    except (ValueError, KeyError, TypeError):
        return []
    rows, seen = [], set()
    for slot in sorted(widgets, key=lambda k: int(k) if str(k).isdigit() else 0):
        for widget in widgets[slot] if isinstance(widgets[slot], list) else []:
            for card in (((widget or {}).get("widget") or {}).get("data") or {}).get("products") or []:
                info = ((card or {}).get("productInfo") or {}).get("value") or {}
                pid = info.get("id")
                price, mrp, currency = _prices(info.get("pricing") or {})
                title = ((info.get("titles") or {}).get("title") or "").strip()
                if not pid or pid in seen or price is None or not title or not info.get("baseUrl"):
                    continue
                seen.add(pid)
                rating = info.get("rating") or {}
                badges = ["Sponsored"] if card.get("adInfo") else []
                badges += [t.get("text") for t in (info.get("productCardTagDetails") or []) if isinstance(t, dict) and t.get("text")][:5]
                stock = ((info.get("availability") or {}).get("displayState") or "").upper()
                rows.append({
                    "marketplace": MARKETPLACE, "country": COUNTRY, "captured_on": captured_on, "page_type": "category", "query": query[:200],
                    "city": "", "pincode": None, "rank": len(rows) + 1, "product_id": str(pid)[:120], "title": " ".join(title.split())[:300],
                    "brand": (info.get("productBrand") or (info.get("titles") or {}).get("superTitle") or "")[:120] or None,
                    "price": price, "mrp": mrp, "currency": currency,
                    "rating": _money(rating.get("average")) if rating.get("count") else None, "rating_count": int(rating.get("count") or 0) or None,
                    "in_stock": None if not stock else stock == "IN_STOCK", "badges": [b[:60] for b in badges], "seller": None,
                    "url": BASE + info["baseUrl"].split("&")[0], "image_url": _image(info.get("media")), "source": "collector",
                })
    return rows


def lean(rows: list[dict]) -> bool:
    """Flipkart sometimes serves lean cards (live 2026-10-28: title, price and MRP only, no brand, rating or stock), varying between requests."""
    return bool(rows) and all(r["rating_count"] is None and r["in_stock"] is None for r in rows)  # the brand has a fallback; these do not


def categories() -> list[dict]:
    """[{query, url}] from FLIPKART_CATEGORIES_JSON (the owner's India categories by default)."""
    return [c for c in json.loads(settings.flipkart_categories_json) if c.get("query") and str(c.get("url", "")).startswith(BASE + "/")]


async def _firecrawl_html(client: httpx.AsyncClient, url: str) -> tuple[str | None, int]:
    if not (settings.flipkart_firecrawl_fallback and settings.firecrawl_api_key):
        return None, 0
    from app.connectors import firecrawl  # imported late: optional fallback
    try:
        page = await firecrawl.scrape(client, url)
    except (firecrawl.FirecrawlError, httpx.HTTPError) as exc:
        logger.warning("flipkart firecrawl fallback %s: %s", url, exc)
        return None, 0
    return (page.html if page.status == 200 else None), page.credits


async def fetch_categories(due: list[dict], today: date) -> Result:
    """Reads each due category page once, the gap apart, robots.txt first."""
    out = Result()
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=30) as client:
        try:
            robots = await client.get(BASE + "/robots.txt")
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(robots.text.splitlines() if robots.status_code == 200 else [])
        except httpx.HTTPError as exc:
            out.failed.append(f"robots.txt: {exc}")
            return out  # no robots.txt read: nothing is fetched
        for i, cat in enumerate(due):
            if not rp.can_fetch("*", cat["url"]):
                out.failed.append(f"{cat['query']}: disallowed by robots.txt")
                continue
            if i:
                await asyncio.sleep(settings.flipkart_page_gap_seconds)
            try:
                response = await client.get(cat["url"])
                status, html = response.status_code, response.text
            except httpx.HTTPError as exc:
                status, html = None, ""
                logger.warning("flipkart %s: %s", cat["url"], exc)
            rows = parse_listing(html, cat["query"], today) if status == 200 else []
            if lean(rows):  # one more read after the gap; keep the richer copy
                await asyncio.sleep(settings.flipkart_page_gap_seconds)
                try:
                    again = parse_listing((await client.get(cat["url"])).text, cat["query"], today)
                except httpx.HTTPError:
                    again = []
                if again and not lean(again):
                    rows = again
                out.lean_retries += 1
            if not rows:
                reason = f"HTTP {status}" if status in REFUSED or status is None else ("bot page" if _BOT.search(html[:20000]) else "no products in the page")
                fallback, credits = await _firecrawl_html(client, cat["url"])
                out.firecrawl_credits += credits
                rows = parse_listing(fallback or "", cat["query"], today)
                if not rows:
                    out.failed.append(f"{cat['query']}: {reason}")
                    continue
            out.rows += rows
            out.read.append(cat["query"])
    return out
