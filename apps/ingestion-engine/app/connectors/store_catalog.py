"""Competitor store catalogues through Firecrawl Cloud (migration 0091; plan and probe: docs/FIRECRAWL_PROBE_2026-10-25.md).

Each run reads the approved stores that are due (weekly by default), one store at a time:
  1. robots.txt (through Firecrawl); a path it disallows is never read, and a store that disallows its product pages is blocked.
  2. Shopify: /products.json?limit=250&page=N until a page comes back empty (1 credit for up to 250 products). A store whose
     products.json is off (404) is read as generic from then on.
  3. Generic: map the site, keep the product links (the store's own pattern, else the common ones) for this market's locale, cap at
     FIRECRAWL_MAX_PAGES_PER_DOMAIN, and read each page. Prices come from JSON-LD Product/Offer, else OpenGraph product tags; a price
     in another currency than the market's is dropped.
  4. One snapshot row per product per day (competitor_product_snapshots), and one "New at <store>" signal for a product seen there
     for the first time.

The five data rules (docs/DATA_ACQUISITION_TIERS.md) hold in code: no logins or cookies (none are sent), public http(s) on ports 80 or
443 and only approved store hosts, redirects included; one request at a time per store and at least FIRECRAWL_PAGE_GAP_SECONDS apart;
short facts only (title cut at 300 characters, no page text kept); a store that blocks is counted, then blocked, never forced. The
anti-bot proxy is used only for a store an admin allowed (allow_stealth).

Credits: every call is claimed first against a day and a month budget (app/quota.py) and the run stops before a call that does not
fit; the account's remainingCredits is checked before each store, and the run stops under FIRECRAWL_CREDIT_RESERVE. A store too big
for what is left keeps a cursor and finishes on the next run. Real creditsUsed is logged per store and in total.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import urllib.robotparser
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.config import MARKET, settings
from app.connectors import firecrawl
from app.db import approved_store_domains, due_store_targets, insert_raw_signals, insert_store_snapshots, known_store_products, update_store_target
from app.quota import release, try_reserve
from app.raw_archive import archive

logger = logging.getLogger(__name__)

SOURCE = "firecrawl_store"
DAY_BUDGET, MONTH_BUDGET = "firecrawl_credits_day", "firecrawl_credits_month"
LLM_PAGE_BUDGET = "firecrawl_llm_pages_day"
SNIPPET = 300
SHOPIFY_PAGE_SIZE = 250
DEFAULT_PRODUCT_PATTERN = re.compile(r"/(products?|p|item)/[^/?#]+", re.I)
BOT_PAGE = re.compile(r"captcha|access denied|pardon our interruption|robot or human|are you a human|verify you are human|px-captcha|"
                      r"cf-chl|incapsula|request unsuccessful", re.I)
BLOCK_STATUSES = {403, 429, 503}
BLOCKED_PAGES_STOP = 3  # product pages refused in a row before a read gives up on the store
AVAILABILITY = {"instock": "in_stock", "limitedavailability": "in_stock", "onlineonly": "in_stock", "outofstock": "out_of_stock",
                "soldout": "out_of_stock", "discontinued": "out_of_stock", "preorder": "preorder", "backorder": "preorder", "presale": "preorder"}


class UnsafeTarget(ValueError):
    pass


class BudgetStop(Exception):
    """The next call does not fit in a budget: the run stops here and says which."""


# --- address safety (ported from scraping-service app/safety.py; Firecrawl fetches from its own network, so no DNS check) ---------

def check_url(url: str, approved: set[str]) -> str:
    """The host of a URL that may be read: http(s), port 80 or 443, no credentials, not an IP address, an approved store (or a
    subdomain of one). Raises UnsafeTarget otherwise. Used before a call and again on the final URL after redirects."""
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https"):
        raise UnsafeTarget("only http and https addresses can be read")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeTarget("the address has no host")
    if parts.username or parts.password:
        raise UnsafeTarget("an address with a user name or password is not allowed")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeTarget("the address has an invalid port") from None
    if port not in (None, 80, 443):
        raise UnsafeTarget("only ports 80 and 443 can be read")
    try:
        ipaddress.ip_address(host)
        raise UnsafeTarget("an IP address is not a store")
    except ValueError:
        pass
    if not any(host == d or host.endswith("." + d) for d in approved):
        raise UnsafeTarget(f"{host} is not an approved store")
    return host


# --- parsing (pure) --------------------------------------------------------------------------------------------------------------

def snippet(text) -> str | None:
    text = " ".join(str(text or "").split())
    return text[:SNIPPET] or None


def money(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return amount if amount >= 0 and amount < Decimal("10000000000") else None


def availability(value) -> str:
    key = re.sub(r"[^a-z]", "", str(value or "").rsplit("/", 1)[-1].lower())
    return AVAILABILITY.get(key, "unknown")


def json_document(text: str):
    """products.json as Firecrawl returns it (the raw body, sometimes inside a <pre>)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


def parse_shopify_products(doc, domain: str, captured_on: date, run_id: str) -> list[dict] | None:
    """One row per product from a products.json page (None when it is not one). Price is the cheapest variant's, with its compare-at
    price; in stock when any variant is. products.json carries no currency."""
    products = doc.get("products") if isinstance(doc, dict) else None
    if not isinstance(products, list):
        return None
    rows = []
    for p in products:
        # A $0 "product" is a store's content page under /products/ (Brooklinen: "Content: Waffle Throw Blanket"), not a price.
        variants = [v for v in p.get("variants") or [] if (money(v.get("price")) or 0) > 0]
        if not p.get("id") or not variants:
            continue
        cheapest = min(variants, key=lambda v: money(v["price"]))
        tags = p.get("tags") or []
        tags = [t.strip() for t in (tags.split(",") if isinstance(tags, str) else tags) if str(t).strip()]
        images = p.get("images") or []
        rows.append({
            "captured_on": captured_on, "domain": domain, "product_key": f"shopify:{p['id']}",
            "url": f"https://{domain}/products/{p['handle']}" if p.get("handle") else None,
            "title": snippet(p.get("title")), "brand": (snippet(p.get("vendor")) or "")[:120] or None,
            "product_type": (snippet(p.get("product_type")) or "")[:120] or None, "tags": [t[:60] for t in tags[:20]],
            "price": money(cheapest["price"]), "compare_at_price": money(cheapest.get("compare_at_price")), "currency": None,
            "availability": "in_stock" if any(v.get("available") for v in variants) else "out_of_stock",
            "rating": None, "reviews": None, "image_url": images[0].get("src") if images and isinstance(images[0], dict) else None,
            "collector_run_id": run_id,
        })
    return rows


def _ld_nodes(html: str):
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            doc = json.loads(m.group(1).strip())
        except ValueError:
            continue
        stack = [doc]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if isinstance(node.get("@graph"), list):
                    stack.extend(node["@graph"])
                yield node


def _types(node: dict) -> set[str]:
    t = node.get("@type")
    return set(t) if isinstance(t, list) else {t}


def _first(value):
    return value[0] if isinstance(value, list) and value else value


def _meta(html: str, prop: str) -> str | None:
    m = re.search(rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']*)', html, re.I) or \
        re.search(rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']{re.escape(prop)}["\']', html, re.I)
    return m.group(1) if m else None


def canonical(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def parse_product_page(html: str, url: str, domain: str, captured_on: date, run_id: str) -> dict | None:
    """A product page's facts: JSON-LD Product/Offer/AggregateOffer/AggregateRating first, OpenGraph product tags second. None when the
    page gives no price."""
    found: dict = {}
    for node in _ld_nodes(html):
        if not ({"Product", "ProductGroup"} & _types(node)):
            continue
        offers = node.get("offers")
        if offers is None and isinstance(node.get("hasVariant"), list) and node["hasVariant"]:
            offers = node["hasVariant"][0].get("offers")
        offers = _first(offers)
        if not isinstance(offers, dict):
            continue
        spec = offers.get("priceSpecification")
        price = money(offers.get("price") if offers.get("price") is not None else offers.get("lowPrice"))
        if price is None and isinstance(_first(spec), dict):
            price = money(_first(spec).get("price"))
        if price is None:
            continue
        brand = node.get("brand")
        rating = node.get("aggregateRating") if isinstance(node.get("aggregateRating"), dict) else {}
        image = _first(node.get("image"))
        spec = _first(spec) if isinstance(_first(spec), dict) else {}
        found = {"title": node.get("name"), "brand": brand.get("name") if isinstance(brand, dict) else brand, "price": price,
                 "currency": offers.get("priceCurrency") or spec.get("priceCurrency"),
                 "availability": availability(offers.get("availability")), "rating": money(rating.get("ratingValue")),
                 "reviews": rating.get("reviewCount") or rating.get("ratingCount"),
                 "image": image.get("url") if isinstance(image, dict) else image,
                 "key": node.get("sku") or node.get("gtin13") or node.get("gtin12") or node.get("gtin") or node.get("mpn")}
        break
    if not found:
        price = money(_meta(html, "product:price:amount") or _meta(html, "og:price:amount"))
        if price is None:
            return None
        found = {"title": _meta(html, "og:title"), "brand": _meta(html, "product:brand"), "price": price,
                 "currency": _meta(html, "product:price:currency") or _meta(html, "og:price:currency"),
                 "availability": availability(_meta(html, "product:availability") or _meta(html, "og:availability")),
                 "rating": None, "reviews": None, "image": _meta(html, "og:image"), "key": None}
    key = f"sku:{snippet(found['key'])[:80]}" if found.get("key") else "url:" + hashlib.sha1(canonical(url).encode()).hexdigest()[:20]
    try:
        reviews = int(found["reviews"]) if found.get("reviews") is not None else None
    except (TypeError, ValueError):
        reviews = None
    currency = str(found["currency"]).upper()[:3] if found.get("currency") else None
    rating = found.get("rating")
    return {"captured_on": captured_on, "domain": domain, "product_key": key, "url": canonical(url), "title": snippet(found.get("title")),
            "brand": (snippet(found.get("brand")) or "")[:120] or None, "product_type": None, "tags": [], "price": found["price"],
            "compare_at_price": None, "currency": currency, "availability": found["availability"],
            "rating": rating if rating is not None and rating <= 5 else None, "reviews": reviews,
            "image_url": str(found["image"])[:1000] if found.get("image") else None, "collector_run_id": run_id}


def parse_extracted(doc, url: str, domain: str, captured_on: date, run_id: str) -> dict | None:
    """A product page's facts from Firecrawl's AI extraction (firecrawl.PRODUCT_SCHEMA). None without a positive price."""
    if not isinstance(doc, dict):
        return None
    price = money(doc.get("price"))
    if not price:
        return None
    sku = snippet(doc.get("sku"))
    stock = doc.get("availability") if doc.get("availability") in ("in_stock", "out_of_stock", "preorder") else "unknown"
    return {"captured_on": captured_on, "domain": domain, "product_key": f"sku:{sku[:80]}" if sku else "url:" + hashlib.sha1(canonical(url).encode()).hexdigest()[:20],
            "url": canonical(url), "title": snippet(doc.get("name")), "brand": (snippet(doc.get("brand")) or "")[:120] or None, "product_type": None,
            "tags": [], "price": price, "compare_at_price": None, "currency": str(doc.get("currency") or "").upper()[:3] or None, "availability": stock,
            "rating": None, "reviews": None, "image_url": None, "collector_run_id": run_id}


async def _llm_page() -> bool:
    """Claims one of today's AI extraction pages (FIRECRAWL_LLM_PAGES_PER_DAY)."""
    if await try_reserve(LLM_PAGE_BUDGET, settings.firecrawl_llm_pages_per_day, period="day"):
        return True
    await release(LLM_PAGE_BUDGET, 1, period="day")
    return False


def product_links(links: list[str], domain: str, pattern: str | None, locale_path: str | None, cap: int) -> list[str]:
    """The store's product pages among a map's links: its own pattern when an admin set one, else the common ones; only this market's
    pages (the store's locale path, or else drop links that name another market); deduplicated; at most `cap`."""
    regex = re.compile(pattern, re.I) if pattern else DEFAULT_PRODUCT_PATTERN
    seen, out = set(), []
    for link in links:
        host = (urlsplit(link).hostname or "").lower()
        if not (host == domain or host.endswith("." + domain)) or not regex.search(link):
            continue
        path = urlsplit(link).path.lower()
        if locale_path:
            if locale_path.lower() not in path:
                continue
        elif re.match(r"^/[a-z]{2}(-[a-z]{2})?/", path) and not any(t in path for t in MARKET.locale_tokens):
            continue  # another country's page (/fi/fi/..., /de-de/...)
        key = canonical(link)
        if key not in seen:
            seen.add(key)
            out.append(link)
        if len(out) >= cap:
            break
    return out


def blocked(page: firecrawl.Page) -> bool:
    """A refusal (403/429/503) or a bot wall. Only a short page is searched for bot words: a real product page can mention
    "captcha" in a newsletter form's script."""
    return page.status in BLOCK_STATUSES or (len(page.html) < 20_000 and bool(BOT_PAGE.search(page.html)))


def robots_for(text: str) -> urllib.robotparser.RobotFileParser:
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(re.sub(r"<[^>]+>", "\n", text).splitlines())
    return rp


def new_product_signal(row: dict) -> dict:
    price = f", {row['price']} {row['currency'] or ''}".rstrip() if row.get("price") is not None else ""
    return {"source": SOURCE, "external_id": f"{row['domain']}:{row['product_key']}", "raw_text": snippet(f"New at {row['domain']}: {row['title'] or 'a product'}{price}"),
            "engagement": None, "url": row.get("url"), "query": row["domain"], "collector": "firecrawl", "collector_run_id": row.get("collector_run_id"),
            "metrics": {"price": str(row["price"]) if row.get("price") is not None else None,
                        "compare_at_price": str(row["compare_at_price"]) if row.get("compare_at_price") is not None else None,
                        "availability": row.get("availability")}}


# --- the run --------------------------------------------------------------------------------------------------------------------

@dataclass
class Spend:
    """Claims every call against the day and month budgets before it is made, and gives back what a call did not cost."""
    used: int = 0

    async def claim(self, cost: int) -> None:
        if not await try_reserve(DAY_BUDGET, settings.firecrawl_credits_per_day, period="day", cost=cost):
            await release(DAY_BUDGET, cost, period="day")
            raise BudgetStop("day budget")
        if not await try_reserve(MONTH_BUDGET, settings.firecrawl_credits_per_month, period="month", cost=cost):
            await release(MONTH_BUDGET, cost, period="month")
            await release(DAY_BUDGET, cost, period="day")
            raise BudgetStop("month budget")

    async def settle(self, claimed: int, charged: int) -> None:
        self.used += charged
        if claimed > charged:
            await release(DAY_BUDGET, claimed - charged, period="day")
            await release(MONTH_BUDGET, claimed - charged, period="month")
        elif charged > claimed:  # dearer than expected (a stealth read's real price is unmeasured): count it all, the next claim stops
            await try_reserve(DAY_BUDGET, 0, period="day", cost=charged - claimed)
            await try_reserve(MONTH_BUDGET, 0, period="month", cost=charged - claimed)


@dataclass
class StoreResult:
    credits: int = 0
    pages: int = 0
    rows: list[dict] = field(default_factory=list)
    blocks: int = 0
    refused: int = 0
    other_currency: int = 0
    finished: bool = False
    cursor: dict | None = None
    kind: str | None = None
    robots_allows: bool | None = None
    error: str | None = None
    stopped: str | None = None  # a budget or the API stopped the whole run during this store
    capped: bool = False  # more products than FIRECRAWL_MAX_PAGES_PER_DOMAIN pages hold: read up to the cap
    products_before: int = 0
    network_errors: int = 0
    llm_pages: int = 0  # pages read by AI extraction (5 credits each)
    llm_capped: bool = False

    @property
    def complete(self) -> bool:
        """The read saw the store's whole catalogue (not capped, nothing refused, blocked or lost on the way)."""
        return self.finished and not (self.capped or self.blocks or self.refused or self.network_errors)


async def _call(spend: Spend, cost: int, coro_factory):
    await spend.claim(cost)
    try:
        result = await coro_factory()
    except Exception:
        await spend.settle(cost, 0)
        raise
    charged = result.credits if isinstance(result, firecrawl.Page) else 1
    await spend.settle(cost, charged)
    return result


async def read_store(client: httpx.AsyncClient, target: dict, approved: set[str], today: date, run_id: str, spend: Spend) -> StoreResult:
    """One store's read, or as much of it as the budgets allow (the rest is in `cursor`)."""
    domain, out = target["domain"], StoreResult()
    stealth = bool(target.get("allow_stealth"))
    page_cost = settings.firecrawl_stealth_credits_per_page if stealth else 1
    cursor = dict(target.get("crawl_cursor") or {})
    out.products_before = int(cursor.get("products") or 0)  # read by earlier, unfinished runs of this read
    gap = settings.firecrawl_page_gap_seconds
    last = [0.0]

    async def fetch(url: str, llm: bool = False) -> firecrawl.Page | None:
        check_url(url, approved)
        wait = gap - (asyncio.get_running_loop().time() - last[0])
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            if llm:
                page = await _call(spend, settings.firecrawl_llm_credits_per_page, lambda: firecrawl.extract_product(client, url, stealth=stealth))
                out.llm_pages += 1
            else:
                page = await _call(spend, page_cost, lambda: firecrawl.scrape(client, url, stealth=stealth))
        except httpx.TransportError as exc:  # a dropped connection or a timeout (live check 2026-10-26): this page only, not the run
            out.network_errors += 1
            logger.warning("firecrawl %s: %s", url, exc)
            return None
        last[0] = asyncio.get_running_loop().time()
        out.credits += page.credits
        out.pages += 1
        if page.final_url:
            try:
                check_url(page.final_url, approved)
            except UnsafeTarget:
                out.refused += 1
                return None
        if blocked(page):
            out.blocks += 1
            return None
        return page

    base = f"https://{domain}"
    try:
        robots_page = await fetch(f"{base}/robots.txt")
        rp = robots_for(robots_page.html if robots_page and robots_page.status == 200 else "")  # no robots.txt: everything allowed
        kind = target.get("kind") or "unknown"

        if kind in ("unknown", "shopify") and not cursor.get("urls"):
            if not rp.can_fetch("*", f"{base}/products.json"):
                kind = "generic"  # robots.txt keeps us off products.json: try the product pages (checked one by one)
            else:
                out.robots_allows = True
            page_no = int(cursor.get("page") or 1)
            while kind != "generic":
                page = await fetch(f"{base}/products.json?limit={SHOPIFY_PAGE_SIZE}&page={page_no}")
                rows = parse_shopify_products(json_document(page.html), domain, today, run_id) if page and page.status == 200 else None
                if rows is None:
                    if page_no == 1 and kind == "unknown":
                        kind = "generic"  # no products.json (404, or a bot wall on it as REI showed): try its product pages
                    elif page_no == 1 and page is not None:
                        kind = "generic"  # products.json turned off since the last read
                    break  # blocked (counted in fetch) or a broken page: the cursor retries it next run
                kind = out.kind = "shopify"
                out.rows.extend(rows)
                if not rows:
                    out.finished = True
                    break
                page_no += 1
                cursor = {"page": page_no, "products": out.products_before + len(out.rows)}
                if page_no > settings.firecrawl_max_pages_per_domain:  # a huge catalogue (Gymshark: 7,000+ products): its first pages only
                    out.finished = out.capped = True
                    break
        out.kind = kind

        if kind == "generic":
            urls = cursor.get("urls")
            if urls is None:
                links = await _call(spend, 1, lambda: firecrawl.map_site(client, base))
                out.credits += 1
                cap = settings.firecrawl_max_pages_per_domain
                urls = product_links(links, domain, target.get("product_url_pattern"), target.get("locale_path"), cap + 1)
                out.capped, urls = len(urls) > cap, urls[:cap]  # more product pages than the cap: a sample, not the catalogue
            else:
                out.capped = bool(cursor.get("capped"))
            allowed = [u for u in urls if rp.can_fetch("*", u)]
            out.robots_allows = bool(allowed) or not urls
            blocked_in_a_row = 0
            use_llm = bool(target.get("use_llm"))
            for i, url in enumerate(allowed):
                cursor = {"urls": allowed[i:], "products": out.products_before + len(out.rows), "capped": out.capped}
                if use_llm and not await _llm_page():
                    out.llm_capped = True  # today's AI pages are used up: the rest waits in the cursor
                    break
                page = await fetch(url, llm=use_llm)
                if page is None:
                    blocked_in_a_row += 1
                    if blocked_in_a_row >= BLOCKED_PAGES_STOP:  # the store is blocking us: stop paying for refusals
                        break
                    continue
                blocked_in_a_row = 0
                row = (parse_extracted(page.json, page.final_url or url, domain, today, run_id) if use_llm
                       else parse_product_page(page.html, page.final_url or url, domain, today, run_id))
                if row and row["currency"] and row["currency"] != MARKET.currency:
                    out.other_currency += 1
                elif row:
                    out.rows.append(row)
            out.finished = not out.llm_capped
    except BudgetStop as exc:
        out.stopped = str(exc)
    except firecrawl.FirecrawlError as exc:
        out.stopped, out.error = f"Firecrawl refused: {exc}", str(exc)
    except UnsafeTarget as exc:
        out.error, out.refused = str(exc), out.refused + 1
    except httpx.TransportError as exc:  # the site map call or DNS failed (live check 2026-10-26): retried next run, not the store's fault
        out.network_errors += 1
        logger.warning("store %s: %s", domain, exc)
    out.cursor = None if out.finished else cursor
    out.kind = out.kind or target.get("kind")
    return out


def _dedupe(rows: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in rows:
        if r["product_key"] not in seen:
            seen.add(r["product_key"])
            out.append(r)
    return out


async def _save(target: dict, result: StoreResult, now: datetime) -> tuple[int, int]:
    """Snapshots, "new at" signals, and what the read learned about the store. Returns (rows inserted, signals). A store's first read is
    its baseline: every product would be "new", so it makes no signals."""
    rows = _dedupe(result.rows)
    signals = 0
    if rows:
        known = await known_store_products(target["domain"])
        inserted = await insert_store_snapshots(rows)
        # "New at" only when this read and the previous one each saw the whole catalogue: a product missing from a sample (a capped
        # read, a refused or failed page) is not new at the store (live check 2026-10-26: IKEA read 5 pages, then 20, made 14 "new").
        if target.get("catalogue_complete") and result.complete:
            signals = await insert_raw_signals([new_product_signal(r) for r in rows if r["product_key"] not in known and r.get("title")])
        await archive("api", SOURCE, rows, domain=target["domain"])
    else:
        inserted = 0
    blocked_now = result.blocks > 0 and not rows
    failed = blocked_now or bool(result.error and not result.stopped) or result.robots_allows is False
    failures = target["consecutive_failures"] + 1 if failed else 0
    values = {"kind": result.kind or target["kind"], "robots_checked_at": now, "robots_allows": result.robots_allows,
              "consecutive_failures": failures, "crawl_cursor": result.cursor,
              "last_error": ("robots.txt disallows the product pages" if result.robots_allows is False else
                             "blocked (403/429/503 or a bot page)" if blocked_now else result.error)}
    if result.finished:
        values.update(last_crawled_at=now, product_count=result.products_before + len(rows), catalogue_complete=result.complete)
    if result.robots_allows is False or failures >= settings.firecrawl_max_consecutive_failures:
        values["blocked_at"] = now  # dropped until an admin unblocks it (Admin -> Stores)
    await update_store_target(target["id"], **values)
    return inserted, signals


async def run_store_catalogs(today: date | None = None) -> dict:
    """The due stores, up to FIRECRAWL_MAX_PARALLEL_DOMAINS at once (each still one request at a time, its pages the gap apart), until they
    are done or a budget, the credit reserve or the API stops the run. A store flagged for AI extraction waits while its daily cap is 0."""
    now = datetime.now(timezone.utc)
    today = today or now.date()
    targets = await due_store_targets(settings.firecrawl_refresh_days, settings.firecrawl_max_domains_per_run, now, settings.firecrawl_generic_refresh_days)
    waiting_for_llm = [t["domain"] for t in targets if t.get("use_llm") and settings.firecrawl_llm_pages_per_day <= 0]
    targets = [t for t in targets if t["domain"] not in waiting_for_llm]
    if not targets:
        return {"due": 0, **({"waiting_for_llm_pages": waiting_for_llm} if waiting_for_llm else {})}
    run_id = f"firecrawl-{uuid.uuid4().hex[:12]}"
    approved = await approved_store_domains()
    spend, summary, failed = Spend(), {}, []
    totals = {"inserted": 0, "signals": 0}
    state: dict = {"stopped": None}
    lanes = asyncio.Semaphore(max(1, settings.firecrawl_max_parallel_domains))
    async with httpx.AsyncClient() as client:
        state["remaining"] = at_start = await firecrawl.credits_left(client)  # a bad key or an empty account fails the run here, before any credit is spent

        async def one(target: dict) -> None:
            async with lanes:
                if state["stopped"]:
                    return
                # ponytail: with parallel lanes the reserve is checked per store, so stores already reading can pass it by a few pages each.
                if state["remaining"] < settings.firecrawl_credit_reserve:
                    state["stopped"] = "credit reserve"
                    return
                result = await read_store(client, target, approved, today, run_id, spend)
                store_inserted, store_signals = await _save(target, result, now)
                totals["inserted"] += store_inserted
                totals["signals"] += store_signals
                summary[target["domain"]] = {"credits": result.credits, "pages": result.pages, "products": len(_dedupe(result.rows)),
                                             "inserted": store_inserted, "new_products": store_signals, "blocks": result.blocks,
                                             "refused": result.refused, "other_currency": result.other_currency, "network_errors": result.network_errors,
                                             "llm_pages": result.llm_pages, "finished": result.finished, "capped": result.capped, "kind": result.kind}
                if result.error:
                    failed.append(f"{target['domain']}: {result.error}")
                try:
                    state["remaining"] = await firecrawl.credits_left(client)
                except httpx.TransportError as exc:  # keep the last figure; the next store's check tries again
                    logger.warning("firecrawl credit usage: %s", exc)
                if result.stopped:
                    state["stopped"] = state["stopped"] or result.stopped

        await asyncio.gather(*(one(t) for t in targets))
    remaining, stopped = state["remaining"], state["stopped"]
    logger.info("store catalogues: %s credits used, %s remaining, stopped=%s", spend.used, remaining, stopped)
    # credits_at_start - remaining_credits should equal credits_used; a gap is spend the run did not see (another caller, a price change).
    return {"due": len(targets), "domains": summary, "credits_used": spend.used, "credits_at_start": at_start, "remaining_credits": remaining, "stopped": stopped,
            "inserted": totals["inserted"], "new_product_signals": totals["signals"], "failed": failed[:10],
            **({"waiting_for_llm_pages": waiting_for_llm} if waiting_for_llm else {})}
