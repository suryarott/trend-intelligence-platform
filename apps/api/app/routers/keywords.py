"""Search & keyword dynamics: for each of the client's product phrases and market ideas, the secondary keywords shoppers use on Google and on
Amazon (keyword_dynamics, collected weekly by the forecasting engine), with volume, change, intent, difficulty and clicks; the keywords surging
across the catalogue; and listing copy written around a product's keywords. Only the client's own phrases are read."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import flipkart
from app.auth.dependencies import CurrentUser, get_current_user
from app.config import settings
from app.db import get_db
from app.listing_keywords import KeywordGap, keyword_gaps, live_title, read_since, related_searches, searched_keywords, top_titles
from app.llm import get_llm_client
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import KeywordDynamic, Product, TrackedKeyword
from app.rank_tracking import ListingRank, asin_of, listing_ranks, readable_phrases, tracked_since

router = APIRouter(prefix="/keywords", tags=["keywords"])
WINDOW_DAYS = 60  # captures older than this are not shown
SURGE_PCT = 20.0  # up this much (Google: over 3 months; Amazon: since the capture before) ...
SURGE_MIN_VOLUME = 100  # ... with at least this many monthly searches, so a jump from 10 to 20 is not "surging"
SURGING_SHOWN = 20
COPY_KEYWORDS = 20


class KeywordRow(BaseModel):
    keyword: str
    marketplace: str  # google | amazon
    search_volume: int | None
    monthly: list[int | None] | None  # Google's last 12 months, oldest first
    change_pct: float | None
    change_basis: str | None  # "3 months" (Google's own) or "since <date>" (Amazon, against the capture before)
    intent: str | None
    difficulty: int | None
    cpc: float | None
    clicks: int | None  # clicks on Bing search ads last month
    impressions: int | None
    ctr_pct: float | None
    surging: bool


class PhraseKeywords(BaseModel):
    phrase: str
    kind: str  # product | idea
    products: list[str]
    product_ids: list[str]
    captured_on: date | None
    google: list[KeywordRow]
    amazon: list[KeywordRow]
    ranks: list[ListingRank] = []  # where the client's own Amazon listings rank under this phrase (app/rank_tracking.py)


class SurgingKeyword(KeywordRow):
    phrase: str


class KeywordsOut(BaseModel):
    tracked: int  # the client's phrases
    checked: int  # of them, with keyword data
    surging: list[SurgingKeyword]
    phrases: list[PhraseKeywords]


def _num(value) -> float | None:
    return None if value is None else float(value)


def keyword_row(r, previous_volume: int | None = None, previous_on: date | None = None) -> KeywordRow:
    """One keyword_dynamics row for the page. Google's change is its own 3-month figure; Amazon's is against the capture before."""
    if r.marketplace == "google":
        change, basis = _num(r.change_3m_pct), ("3 months" if r.change_3m_pct is not None else None)
    elif previous_volume and r.search_volume is not None:
        change, basis = round(100 * (r.search_volume / previous_volume - 1), 1), f"since {previous_on}"
    else:
        change, basis = None, None
    ctr = round(100 * r.clicks / r.impressions, 1) if r.clicks is not None and r.impressions else None
    surging = change is not None and change >= SURGE_PCT and (r.search_volume or 0) >= SURGE_MIN_VOLUME
    return KeywordRow(keyword=r.keyword, marketplace=r.marketplace, search_volume=r.search_volume, monthly=r.monthly, change_pct=change, change_basis=basis,
                      intent=r.intent, difficulty=r.difficulty, cpc=_num(r.cpc), clicks=r.clicks, impressions=r.impressions, ctr_pct=ctr, surging=surging)


async def _client_phrases(db: AsyncSession) -> dict[str, dict]:
    """{phrase: {kind, products, product_ids, own}} for the client's catalogue products, then its market ideas (`own`: the catalogue
    products themselves). Catalogue products come first in each phrase's lists, so the page's "Write listing copy" (product_ids[0]) is
    always for a product the client sells."""
    out: dict[str, dict] = {}
    for p in (await db.execute(select(Product).order_by(Product.status == WATCH_STATUS, Product.created_at))).scalars().all():
        phrase = search_keyword(p)
        if not phrase:
            continue
        # catalogue products come first, so a phrase the client sells is a product phrase even if it is also an idea
        entry = out.setdefault(phrase, {"kind": "idea" if p.status == WATCH_STATUS else "product", "products": [], "product_ids": [], "own": []})
        entry["products"].append(p.name)
        entry["product_ids"].append(str(p.id))
        if p.status != WATCH_STATUS:
            entry["own"].append(p)
    return out


@router.get("", response_model=KeywordsOut)
async def keywords(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> KeywordsOut:
    phrases = await _client_phrases(db)
    k = KeywordDynamic
    rows = (await db.execute(select(k).where(k.phrase.in_(list(phrases)), k.captured_on >= date.today() - timedelta(days=WINDOW_DAYS)))).scalars().all() if phrases else []
    by_phrase: dict[str, dict[date, list]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_phrase[r.phrase][r.captured_on].append(r)
    ranks = await listing_ranks(db, {ph: info["own"] for ph, info in phrases.items()})
    out: list[PhraseKeywords] = []
    surging: list[SurgingKeyword] = []
    for phrase, info in phrases.items():
        days = by_phrase.get(phrase)
        newest = max(days) if days else None
        previous_on = max((d for d in days if d < newest), default=None) if days else None
        before = {(r.marketplace, r.keyword): r.search_volume for r in days[previous_on]} if previous_on else {}
        made = [keyword_row(r, before.get((r.marketplace, r.keyword)), previous_on) for r in days[newest]] if newest else []
        made.sort(key=lambda row: -(row.search_volume or 0))
        out.append(PhraseKeywords(phrase=phrase, kind=info["kind"], products=info["products"], product_ids=info["product_ids"], captured_on=newest,
                                  google=[m for m in made if m.marketplace == "google"], amazon=[m for m in made if m.marketplace == "amazon"],
                                  ranks=ranks.get(phrase, [])))
        surging += [SurgingKeyword(**m.model_dump(), phrase=phrase) for m in made if m.surging]
    surging.sort(key=lambda s: (-(s.change_pct or 0), -(s.search_volume or 0)))
    out.sort(key=lambda p: (p.captured_on is None, p.kind != "product", p.phrase))
    return KeywordsOut(tracked=len(phrases), checked=sum(1 for p in out if p.captured_on), surging=surging[:SURGING_SHOWN], phrases=out)


class PhraseGaps(BaseModel):
    phrase: str
    tracked: bool  # a phrase the client tracks for this product, not the product's own
    captured_on: date | None  # the Amazon read the top listings come from
    top_listings: int  # how many top listings' titles were compared
    covered: list[str]  # the top listings' common terms the title already has
    gaps: list[KeywordGap]


class FlipkartGaps(BaseModel):
    """The missing keywords of the client's Flipkart title against the top Flipkart listings of each phrase (app/flipkart.py)."""
    fsn: str | None
    title: str
    title_source: str  # flipkart (its listing as a Flipkart search last showed it) | catalogue
    phrases: list[PhraseGaps]


class ListingGapsOut(BaseModel):
    product: str
    asin: str | None
    title: str  # what was compared
    title_source: str  # amazon (the live listing as last read) | catalogue (the product's name here: its listing was not in the results read)
    phrases: list[PhraseGaps]
    flipkart: FlipkartGaps | None = None  # India: the same against the top Flipkart listings


async def _phrase_gaps(db: AsyncSession, phrase: str, tracked: bool, after: date | None, title: str, description: str) -> PhraseGaps:
    """The missing keywords for one phrase, from its newest Amazon read, keyword read and related searches."""
    captured_on, titles = await top_titles(db, phrase, after)
    keywords = await searched_keywords(db, phrase, after)
    related = await related_searches(db, phrase, after)
    gaps, covered = keyword_gaps(title, description, titles, keywords, related)
    return PhraseGaps(phrase=phrase, tracked=tracked, captured_on=captured_on, top_listings=len(titles), covered=covered, gaps=gaps)


async def _flipkart_phrase_gaps(db: AsyncSession, phrase: str, tracked: bool, after: date | None, title: str, description: str) -> PhraseGaps:
    """The missing keywords for one phrase against its newest Flipkart search and keyword read (Amazon's related searches are Amazon's own)."""
    captured_on, titles = await flipkart.top_titles(db, phrase, read_since(None, after))
    gaps, covered = keyword_gaps(title, description, titles, await searched_keywords(db, phrase, after), [])
    return PhraseGaps(phrase=phrase, tracked=tracked, captured_on=captured_on, top_listings=len(titles), covered=covered, gaps=gaps)


async def _flipkart_gaps(db: AsyncSession, product: Product, phrases: list[str], own: str, since: dict[str, date]) -> FlipkartGaps:
    live = await flipkart.live_title(db, product.flipkart_fsn, read_since(None))
    title = live or product.name
    out = [await _flipkart_phrase_gaps(db, ph, ph != own, since.get(ph), title, product.description or "") for ph in phrases]
    return FlipkartGaps(fsn=product.flipkart_fsn, title=title, title_source="flipkart" if live else "catalogue", phrases=out)


@router.get("/gaps", response_model=ListingGapsOut)
async def listing_gaps(product_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> ListingGapsOut:
    """The keywords missing from a product's listing title, per phrase: its own phrase, then the phrases it tracks."""
    product = await db.get(Product, product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    own = search_keyword(product)
    tracked = (await db.execute(select(TrackedKeyword.phrase).where(TrackedKeyword.product_id == product.id).order_by(TrackedKeyword.created_at))).scalars().all()
    since = await tracked_since(db, await readable_phrases(db))
    phrases = list(dict.fromkeys([p for p in [own, *tracked] if p]))
    if not phrases:
        raise HTTPException(status_code=409, detail="This product has no search phrase yet.")
    asin = asin_of(product)
    live = await live_title(db, asin)
    title = live or product.name
    out = [await _phrase_gaps(db, ph, ph != own, since.get(ph), title, product.description or "") for ph in phrases]
    on_flipkart = await _flipkart_gaps(db, product, phrases, own, since) if settings.market == "IN" else None
    return ListingGapsOut(product=product.name, asin=asin, title=title, title_source="amazon" if live else "catalogue", phrases=out,
                          flipkart=on_flipkart)


class CopyIn(BaseModel):
    product_id: uuid.UUID
    keywords: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]] = Field(default=[], max_length=COPY_KEYWORDS)
    # the client's picks (from the missing keywords): written in first, then the most searched


class Faq(BaseModel):
    question: str
    answer: str


class ListingCopyOut(BaseModel):
    product: str
    keywords: list[str]  # what the copy was written around, most searched first
    title: str
    bullets: list[str]
    description: str
    faqs: list[Faq]


@router.post("/listing-copy", response_model=ListingCopyOut)
async def listing_copy(payload: CopyIn, current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> ListingCopyOut:
    product = await db.get(Product, payload.product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    phrase = search_keyword(product)
    k = KeywordDynamic
    newest = await db.scalar(select(k.captured_on).where(k.phrase == phrase).order_by(k.captured_on.desc()).limit(1)) if phrase else None
    if newest is None and not payload.keywords:
        raise HTTPException(status_code=409, detail="No keyword data for this product yet: it arrives with the weekly keyword refresh.")
    rows = (await db.execute(select(k).where(k.phrase == phrase, k.captured_on == newest))).scalars().all() if newest else []
    ranked = sorted(rows, key=lambda r: -(r.search_volume or 0))
    words = list(dict.fromkeys([w.lower() for w in payload.keywords] + [r.keyword for r in ranked]))[:COPY_KEYWORDS]
    try:
        copy = await get_llm_client().write_listing_copy(product.name, product.description or "", words)
    except Exception as exc:  # noqa: BLE001 — the writer is an outside service: say so plainly
        raise HTTPException(status_code=503, detail="The listing writer is unavailable right now; try again in a minute.") from exc
    return ListingCopyOut(product=product.name, keywords=words, title=copy.title, bullets=copy.bullets, description=copy.description,
                          faqs=[Faq(question=q, answer=a) for q, a in copy.faqs])
