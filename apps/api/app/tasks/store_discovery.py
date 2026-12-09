"""Celery task: discover_competitor_stores — approves competitor stores by itself, so the product scraper has stores to read without
waiting for an admin (on 2026-12-09 no store had ever been approved, in either market, and the feature produced nothing).

Candidates, once a day, before the store list is exported to the scraper (app/tasks/store_export.py, 02:05 UTC):
- the stores clients named as competitors (Admin -> Stores, `pending`);
- the sellers in this market's Google Shopping results (merchant_search_prices, last LOOKBACK_DAYS) seen MIN_OFFERS times or more. Most
  are marketplaces and chains (Walmart, Target, Amazon.in, Myntra); they fail the check below, so no list of them is kept.

A candidate is approved only when it is a store the scraper can read openly and cheaply: a public https site that answers Shopify's
/products.json with products, whose robots.txt allows that path, and, for a seller name, whose own shop name (/meta.json) matches the
seller. At most MAX_NEW a day and MAX_AUTO in all; `source` is "auto" and `notes` say why, so an admin sees it on Admin -> Stores and can
reject it (a rejected store is never approved again). STORES_AUTO_APPROVE=false turns this off.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.robotparser import RobotFileParser

import httpx
from sqlalchemy import func, select, text

from app.config import settings
from app.db import fresh_worker_session
from app.jobs import track_job
from app.models import CollectorScrapeTarget
from app.routers.admin_stores import store_domain
from app.webhook_safety import webhook_url_problem
from app.worker import celery_app

LOOKBACK_DAYS = 30
MIN_OFFERS = 5  # a seller must show up this often in the market's Google Shopping results to be worth a look
MAX_SELLERS = 40  # the most frequent sellers checked a day
MAX_NEW = 5  # stores approved a day
MAX_AUTO = 25  # stores approved this way in all; past it an admin decides
# The product scraper's own store reader identifies itself this way (adapters/stores.py); checked as the same reader.
USER_AGENT = "Mozilla/5.0 (compatible; TrendIntelScraper/0.1; competitor price reader)"
ROBOTS_AGENT = "TrendIntelScraper"
# Shopify answers a burst from one address with 429 "local_rate_limited" (seen 2026-12-09): one store at a time, a pause between,
# one slow retry. A store still refusing is tried again the next day, not judged.
PAUSE_SECONDS = 3.0
RETRY_AFTER_SECONDS = 20.0
# Words a seller name carries that are not part of the shop's name: "Anker US", "Walmart - Seller", "ZARA India".
_SUFFIXES = re.compile(r"(\s*-\s*seller|\s+(us|usa|india|in|official|store|shop|online))+$", re.I)
TLDS = {"US": (".com",), "IN": (".in", ".com", ".co.in")}


def _letters(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def domain_guesses(seller: str, market: str) -> list[str]:
    """The domains a seller name may be: the name itself when it is one ("palmonas.com"), else its letters plus the market's usual
    endings ("Rogue Fitness" -> roguefitness.com)."""
    if domain := store_domain(seller):
        return [domain]
    slug = _letters(_SUFFIXES.sub("", seller.strip()))
    return [slug + tld for tld in TLDS.get(market, (".com",))] if len(slug) >= 3 else []


def names_match(seller: str, shop_name: str | None) -> bool:
    a, b = _letters(_SUFFIXES.sub("", seller)), _letters(shop_name)
    return bool(a and b) and (a in b or b in a)


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response | None:
    for attempt in range(2):
        try:
            response = await client.get(url)
        except httpx.HTTPError:
            return None
        if response.status_code != 429 or attempt:
            return response
        await asyncio.sleep(RETRY_AFTER_SECONDS)
    return None


async def check_store(domain: str, seller: str | None = None, client: httpx.AsyncClient | None = None) -> tuple[bool, str]:
    """(True, why) when `domain` is a public Shopify store with products that robots.txt lets us read, and, given a seller name, the
    shop's own name matches it; else (False, why). One redirect to the same domain (allbirds.com -> www.allbirds.com) is followed."""
    if problem := await webhook_url_problem(f"https://{domain}/"):  # public addresses only: the domain came from outside data
        return False, problem
    own = client is None
    client = client or httpx.AsyncClient(timeout=10.0, headers={"User-Agent": USER_AGENT})
    try:
        base = f"https://{domain}"
        response = await _get(client, f"{base}/products.json?limit=1")
        if response is not None and response.is_redirect:
            location = response.headers.get("location", "")
            if store_domain(location) != domain:
                return False, "redirects to another site"
            base = location.split("/products.json")[0].rstrip("/")
            response = await _get(client, f"{base}/products.json?limit=1")
        if response is not None and response.status_code == 429:
            return False, "rate limited: tried again tomorrow"
        if response is None or response.status_code != 200:
            return False, "not a Shopify store (no products.json)"
        try:
            products = response.json().get("products")
        except (ValueError, AttributeError):
            products = None
        if not products:
            return False, "not a Shopify store (no products.json)"
        robots = await _get(client, f"{base}/robots.txt")
        parser = RobotFileParser()
        parser.parse(robots.text.splitlines() if robots is not None and robots.status_code == 200 else [])
        if not parser.can_fetch(ROBOTS_AGENT, f"{base}/products.json"):
            return False, "robots.txt disallows reading products.json"
        if seller and store_domain(seller) != domain:
            meta = await _get(client, f"{base}/meta.json")
            try:
                shop_name = meta.json().get("name") if meta is not None and meta.status_code == 200 else None
            except (ValueError, AttributeError):
                shop_name = None
            if not names_match(seller, shop_name):
                return False, f"the shop's name ({shop_name or 'unknown'}) is not the seller's"
        return True, "a Shopify store whose robots.txt allows reading its products"
    finally:
        if own:
            await client.aclose()


async def frequent_sellers(db) -> list[tuple[str, int]]:
    rows = await db.execute(text(
        "SELECT x->>'seller' AS seller, count(*) AS n FROM merchant_search_prices, jsonb_array_elements(offers) x "
        "WHERE offers IS NOT NULL AND coalesce(captured_at, created_at) > :since AND coalesce(x->>'seller', '') <> '' "
        "GROUP BY 1 HAVING count(*) >= :min ORDER BY n DESC LIMIT :max"),
        {"since": datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS), "min": MIN_OFFERS, "max": MAX_SELLERS})
    return [(r.seller, r.n) for r in rows]


@celery_app.task(name="app.tasks.store_discovery.discover_competitor_stores_task")
def discover_competitor_stores_task() -> dict:
    return asyncio.run(discover_competitor_stores())


@track_job("discover_competitor_stores")
async def discover_competitor_stores(client: httpx.AsyncClient | None = None, pause=lambda: asyncio.sleep(PAUSE_SECONDS)) -> dict:
    if not settings.stores_auto_approve:
        return {"skipped_disabled": True, "reason": "STORES_AUTO_APPROVE is off"}
    market = settings.market.upper()
    approved: list[str] = []
    async with fresh_worker_session() as db:
        known = {t.domain: t for t in (await db.execute(select(CollectorScrapeTarget))).scalars().all()}
        room = MAX_AUTO - (await db.scalar(select(func.count()).where(CollectorScrapeTarget.source == "auto",
                                                                        CollectorScrapeTarget.status == "approved")) or 0)
        budget = min(MAX_NEW, max(room, 0))
        # Client-named competitors first: a client asked for them.
        for row in [t for t in known.values() if t.status == "pending" and t.source == "client"]:
            if len(approved) >= budget:
                break
            ok, why = await check_store(row.domain, client=client)
            await pause()
            row.notes, row.updated_at = f"Auto-check {datetime.now(timezone.utc):%Y-%m-%d}: {why}", datetime.now(timezone.utc)
            if ok:
                row.status, row.kind = "approved", "shopify"
                approved.append(row.domain)
        checked = 0
        for seller, offers in await frequent_sellers(db):
            if len(approved) >= budget:
                break
            for domain in domain_guesses(seller, market):
                if domain in known:  # pending, approved or rejected: decided elsewhere
                    break
                checked += 1
                ok, _ = await check_store(domain, seller=seller, client=client)
                await pause()
                if ok:
                    db.add(CollectorScrapeTarget(
                        domain=domain, status="approved", source="auto", kind="shopify", suggested_name=seller,
                        notes=f"Approved automatically {datetime.now(timezone.utc):%Y-%m-%d}: sells in {offers} Google Shopping offers "
                              f"in {market} in {LOOKBACK_DAYS} days; a Shopify store whose robots.txt allows reading its products"))
                    known[domain] = None
                    approved.append(domain)
                    break
        await db.commit()
    return {"approved": approved, "sellers_checked": checked, "left_before_cap": max(room - len(approved), 0)}


if __name__ == "__main__":  # a dry look at what would be approved, without writing: python -m app.tasks.store_discovery
    async def _dry() -> None:
        async with fresh_worker_session() as db:
            sellers = await frequent_sellers(db)
        for seller, n in sellers:
            for domain in domain_guesses(seller, settings.market.upper()):
                ok, why = await check_store(domain, seller=seller)
                await asyncio.sleep(PAUSE_SECONDS)
                print(json.dumps({"seller": seller, "offers": n, "domain": domain, "ok": ok, "why": why}))
                if ok:
                    break
    asyncio.run(_dry())
