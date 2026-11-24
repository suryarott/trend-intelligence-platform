"""Market discovery: product categories a client chooses to explore beyond their catalogue and their onboarding industries ("air fryer",
"saree"). Each is stored as a hidden market idea (a Product with status 'watchlist', app/market_watchlist.py) whose search phrase is the
category itself, so the whole existing pipeline treats it like the industry ideas, in both markets, with no new collector:

- app/tasks/client_keywords.py publishes it to the collectors (before the industry ideas, DISCOVERY_SOURCE first): the Amazon search
  snapshots (amazon.com or amazon.in by the server's market), Google Trends and keyword volume, the social collectors, and the keyword file
  the product scraper searches on every site of the market (Walmart, eBay, Etsy, Wayfair; Flipkart, Ajio, Nykaa, Croma)
- app/upside.py and app/marketplace_candidates.py read the listings found for it as upside candidates; the mapping step scores trends
  against it ("market idea, not in your catalogue"); the Discover page shows its rising searches and fast sellers

Searches are public data shared by every client (keyed by phrase, never by client), so a category two clients choose is bought once. The
spend stays inside the collectors' own daily budgets; MAX_CATEGORIES keeps one client from filling the shared seed list
(settings.client_seed_keywords_total).

industry_watch ideas are owned by app/market_watchlist.sync_watchlist (it deletes what the industries no longer list); discovery categories
have their own source so that sync never touches them.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import delete, func, select

from app.llm import get_embedding_client
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, Product, TrendProductMapping
from app.opportunity_cleanup import expire_orphaned_opportunities

DISCOVERY_SOURCE = "market_discovery"
MAX_CATEGORIES = 10
MIN_LENGTH, MAX_LENGTH, MAX_WORDS = 3, 60, 6
_ALLOWED = re.compile(r"[^a-z0-9&'\- ]")


class CategoryError(ValueError):
    """A category that cannot be added; the message is shown to the client as it is."""


class CategoryLimit(CategoryError):
    pass


class DuplicateCategory(CategoryError):
    pass


def clean_category(raw: str) -> str:
    """The category as a search phrase: lower case, single spaces, letters, digits and & ' - only. Raises CategoryError when it is not one."""
    phrase = " ".join(_ALLOWED.sub(" ", str(raw or "").lower()).split())
    if len(phrase) < MIN_LENGTH or not re.search(r"[a-z]", phrase):
        raise CategoryError("Enter a product category, for example “air fryer” or “cotton saree”.")
    if len(phrase) > MAX_LENGTH or len(phrase.split()) > MAX_WORDS:
        raise CategoryError(f"Keep it to a short search phrase: at most {MAX_WORDS} words and {MAX_LENGTH} characters.")
    return phrase


async def list_categories(db) -> list[tuple[Product, object]]:
    """The client's discovery categories, oldest first, each with the first day its Amazon search was read (None: not searched yet).
    The tenant must already be set on `db`."""
    products = (await db.execute(select(Product).where(Product.source == DISCOVERY_SOURCE).order_by(Product.created_at))).scalars().all()
    phrases = [search_keyword(p) for p in products]
    first = dict((await db.execute(
        select(AmazonListingSnapshot.phrase, func.min(AmazonListingSnapshot.captured_on))
        .where(AmazonListingSnapshot.phrase.in_(phrases)).group_by(AmazonListingSnapshot.phrase)
    )).all()) if phrases else {}
    return [(p, first.get(phrase)) for p, phrase in zip(products, phrases)]


async def add_category(db, organization_id: uuid.UUID, raw: str) -> Product:
    """Add one category for the client (tenant set on `db`; the caller commits). Raises CategoryError, CategoryLimit or DuplicateCategory."""
    phrase = clean_category(raw)
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    if any(search_keyword(p) == phrase for p in products):
        raise DuplicateCategory(f"“{phrase}” is already searched for you (in your catalogue or your industries' ideas).")
    if sum(p.source == DISCOVERY_SOURCE for p in products) >= MAX_CATEGORIES:
        raise CategoryLimit(f"You explore {MAX_CATEGORIES} categories already: remove one to add another.")
    try:
        embedding = await get_embedding_client().embed_document(phrase)
    except Exception:  # noqa: BLE001 — the mapping step fills a missing embedding in later (as for industry ideas)
        embedding = None
    product = Product(organization_id=organization_id, name=phrase, description=f"Products sold as {phrase}", category=None,
                      source=DISCOVERY_SOURCE, status=WATCH_STATUS, description_embedding=embedding, attributes={"search_query": [phrase]})
    db.add(product)
    await db.flush()
    return product


async def remove_category(db, organization_id: uuid.UUID, product_id: uuid.UUID) -> bool:
    """Remove one of the client's categories, its trend matches and the opportunities that existed only because of it (tenant set on `db`;
    the caller commits). False when the client has no such category."""
    product = await db.get(Product, product_id)  # RLS: another client's product is not found
    if product is None or product.source != DISCOVERY_SOURCE:
        return False
    await db.execute(delete(TrendProductMapping).where(TrendProductMapping.product_id == product.id))
    await db.execute(delete(Product).where(Product.id == product.id))
    await expire_orphaned_opportunities(db, organization_id)
    return True
