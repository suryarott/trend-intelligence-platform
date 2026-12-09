"""Rank tracker (docs/KEYWORD_RANK_TRACKER_PROMPT.md, phase 1): where the client's Amazon listings rank under the phrases it tracks, the change
since about a week before, a top-10 / top-50 overview per product, each phrase's monthly searches and history. The maths and the rules on
which phrases are read are in app/rank_tracking.py. Everything here is the client's own data (RLS); the Amazon captures are read only for
the client's own phrases."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.config import settings
from app.db import get_db
from app.models import AmazonRelatedSearch, KeywordDynamic, ListingChange, Organization, Product, RankEvent, TrackedCompetitor, TrackedKeyword
from app.market_trend import search_keyword
from app.routers.keywords import SURGE_MIN_VOLUME, SURGE_PCT
from app.switches import GOOGLE_RANKS, RANK_NEW_PHRASES, is_on
from app.flipkart import PhraseVelocity, phrase_velocity
from app.rank_tracking import ASIN, WINDOW_DAYS, ProductRanks, RankPoint, asin_of, clean_phrase, history, readable_phrases, tracked_since, tracker
from app.tasks.rank_events import headline
from app import google_ranks, page1, seo_tips
from app.listing_keywords import live_title, related_searches, searched_keywords, top_titles
from app.google_ranks import GoogleTop
from app.page1 import Page1Report

router = APIRouter(prefix="/rank-tracker", tags=["rank-tracker"])
RISING_SHOWN = 8  # rising phrases suggested per product
RISING_DAYS = 21  # how recent a keyword read or Amazon search must be to suggest from it
COMPETITORS_PER_PRODUCT = 10
EVENTS_DAYS = 30
CHANGES_SHOWN = 50  # listing changes returned per product


class RisingPhrase(BaseModel):
    phrase: str
    source: str  # google (surging on Google, the weekly keyword read) | amazon (Amazon's own related searches)
    search_volume: int | None
    change_pct: float | None  # Google's 3-month change


class TrackerOut(BaseModel):
    products: list[ProductRanks]
    rising: dict[str, list[RisingPhrase]] = {}  # product id -> rising phrases it does not track yet
    new_phrases_on: bool = False  # the paid read of phrases beyond the client's own products is switched on
    available_phrases: list[str]  # the client's own phrases, read at no extra cost
    tracked: int  # phrases added by the client (the products' own phrases are not counted)
    cap: int
    refresh_days: int
    as_of: date | None  # the newest capture shown
    website: str | None = None  # the client's own site, for the Google column (Organization.website_domain)
    google_on: bool = False  # the paid Google read is switched on in Admin


class TrackIn(BaseModel):
    product_id: uuid.UUID
    phrase: str = Field(min_length=2, max_length=100)
    tag: str | None = Field(default=None, max_length=40)


class CompetitorIn(BaseModel):
    product_id: uuid.UUID
    asin: str = Field(min_length=10, max_length=10)
    label: str | None = Field(default=None, max_length=80)


class CompetitorOut(BaseModel):
    id: str
    product_id: str
    asin: str
    label: str | None


class EventOut(BaseModel):
    id: str
    product_id: str
    phrase: str
    kind: str
    surface: str = "amazon"  # amazon | google
    captured_on: date
    headline: str
    notify_status: str | None


class TrackedOut(BaseModel):
    id: str
    product_id: str
    phrase: str
    tag: str | None


@router.get("", response_model=TrackerOut)
async def get_tracker(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> TrackerOut:
    website = await _website(db, current_user)
    products, readable, gap = await tracker(db, website=website)
    titles = await seo_tips.live_titles(db, {p.asin for p in products if p.asin})
    for p in products:
        p.tips = seo_tips.ordered([t for r in p.phrases for t in seo_tips.tips_for(r, titles.get(p.asin or ""))])
    tracked = await db.scalar(select(func.count()).select_from(TrackedKeyword)) or 0
    days = [r.captured_on for p in products for r in p.phrases if r.captured_on]
    return TrackerOut(products=products, available_phrases=sorted(readable), tracked=tracked, cap=settings.tracked_keywords_per_org,
                      refresh_days=gap, as_of=max(days, default=None), rising=await rising_phrases(db, products),
                      new_phrases_on=await is_on(db, RANK_NEW_PHRASES), website=website, google_on=await is_on(db, GOOGLE_RANKS))


async def _website(db, current_user: CurrentUser) -> str | None:
    org = await db.get(Organization, current_user.organization_id)
    return org.website_domain if org else None


async def rising_phrases(db, products: list[ProductRanks]) -> dict[str, list[RisingPhrase]]:
    """Per product, the phrases rising around its own phrase that it does not track yet: Google keywords surging in the weekly keyword read
    (the Keywords page's rule) first, by growth, then Amazon's own related searches on the newest Amazon read. Only the client's own
    phrases are looked up (its products, RLS)."""
    by_id = {str(p.id): p for p in (await db.execute(select(Product).where(Product.id.in_([uuid.UUID(x.product_id) for x in products])))).scalars().all()}
    own = {pid: ph for pid, p in by_id.items() if (ph := search_keyword(p))}
    if not own:
        return {}
    since = date.today() - timedelta(days=RISING_DAYS)
    k, a = KeywordDynamic, AmazonRelatedSearch
    google = (await db.execute(select(k).where(k.phrase.in_(set(own.values())), k.marketplace == "google", k.captured_on >= since,
                                                k.change_3m_pct >= SURGE_PCT, k.search_volume >= SURGE_MIN_VOLUME)
                               .order_by(k.change_3m_pct.desc()))).scalars().all()
    related = (await db.execute(select(a).where(a.phrase.in_(set(own.values())), a.captured_on >= since)
                                .order_by(a.captured_on.desc(), a.position))).scalars().all()
    newest = {}
    for r in related:
        newest.setdefault(r.phrase, r.captured_on)
    out: dict[str, list[RisingPhrase]] = {}
    for p in products:
        phrase = own.get(p.product_id)
        if not phrase:
            continue
        taken = {r.phrase for r in p.phrases}
        picks: dict[str, RisingPhrase] = {}
        for g in google:
            kw = clean_phrase(g.keyword)
            if g.phrase == phrase and kw not in taken and kw not in picks:
                picks[kw] = RisingPhrase(phrase=kw, source="google", search_volume=g.search_volume, change_pct=float(g.change_3m_pct))
        for r in related:
            kw = clean_phrase(r.related)
            if r.phrase == phrase and r.captured_on == newest[phrase] and kw not in taken and kw not in picks:
                picks[kw] = RisingPhrase(phrase=kw, source="amazon", search_volume=None, change_pct=None)
        if picks:
            out[p.product_id] = list(picks.values())[:RISING_SHOWN]
    return out


@router.get("/history", response_model=list[RankPoint])
async def get_history(
    product_id: uuid.UUID, phrase: str = Query(min_length=1, max_length=100),
    current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> list[RankPoint]:
    product = await db.get(Product, product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return await history(db, product, clean_phrase(phrase))


@router.get("/google", response_model=GoogleTop)
async def get_google_top(
    phrase: str = Query(min_length=1, max_length=100),
    current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> GoogleTop:
    """Who ranks on Google's page 1 for one of the client's phrases, its own site marked (app/google_ranks.py). Read only for a phrase the
    client owns or tracks, and for a tracked phrase only from reads after it started tracking it."""
    phrase = clean_phrase(phrase)
    readable = await readable_phrases(db)
    after = (await tracked_since(db, readable)).get(phrase)
    if phrase not in readable and after is None:
        return GoogleTop(phrase=phrase, captured_on=None, depth=None, features=[], results=[], mine=None)
    return await google_ranks.top(db, phrase, await _website(db, current_user), after)


@router.get("/search-terms", response_model=seo_tips.SearchTerms)
async def get_search_terms(product_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> seo_tips.SearchTerms:
    """Amazon backend search terms for one product (app/seo_tips.py): the searched words of its own and tracked phrases that its live title
    lacks. Only the client's own phrases, and a tracked phrase only from reads after it started tracking it."""
    product = await db.get(Product, product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    readable = await readable_phrases(db)
    since = await tracked_since(db, readable)
    own = search_keyword(product)
    tracked = (await db.execute(select(TrackedKeyword.phrase).where(TrackedKeyword.product_id == product.id))).scalars().all()
    phrases = [p for p in dict.fromkeys([own, *tracked]) if p and (p in readable or p in since)]
    keywords, related, tops = [], [], []
    for ph in phrases:
        after = since.get(ph)
        keywords += [(k, v) for k, _, v, _ in await searched_keywords(db, ph, after)]
        related += await related_searches(db, ph, after)
        tops += (await top_titles(db, ph, after))[1]
    title = await live_title(db, asin_of(product)) or product.name
    terms, words = seo_tips.backend_terms(title, keywords, related, seo_tips.brand_words(tops))
    return seo_tips.SearchTerms(terms=terms, words=words, bytes=len(terms.encode()), phrases=phrases)


@router.get("/page1", response_model=Page1Report)
async def get_page1(
    product_id: uuid.UUID, phrase: str = Query(min_length=1, max_length=100),
    current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Page1Report:
    """Why the product is not on Amazon's page 1 under the phrase, and what to change (app/page1.py). Read only for a phrase the client
    owns or tracks, and for a tracked phrase only from reads after it started tracking it (as the history)."""
    product = await db.get(Product, product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    phrase = clean_phrase(phrase)
    readable = await readable_phrases(db)
    after = (await tracked_since(db, readable)).get(phrase)
    if phrase not in readable and after is None:
        return page1.benchmark(phrase, None, None, None, None, [], [], 0)
    return await page1.report(db, phrase, asin_of(product), product.description or "", after)


class ChangeIn(BaseModel):
    product_id: uuid.UUID
    changed_on: date
    what: str = Field(pattern="^(title|price|images|coupon|other)$")
    note: str | None = Field(default=None, max_length=200)


class ChangeOut(BaseModel):
    id: str
    product_id: str
    changed_on: date
    what: str
    note: str | None


def _change_out(c: ListingChange) -> ChangeOut:
    return ChangeOut(id=str(c.id), product_id=str(c.product_id), changed_on=c.changed_on, what=c.what, note=c.note)


@router.get("/changes", response_model=list[ChangeOut])
async def list_changes(product_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> list[ChangeOut]:
    """The changes the client marked on one listing, newest first (RLS: its own only)."""
    rows = (await db.execute(select(ListingChange).where(ListingChange.product_id == product_id)
                             .order_by(ListingChange.changed_on.desc(), ListingChange.created_at.desc()).limit(CHANGES_SHOWN))).scalars().all()
    return [_change_out(c) for c in rows]


@router.post("/changes", response_model=ChangeOut, status_code=201)
async def add_change(
    payload: ChangeIn, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> ChangeOut:
    if payload.changed_on > date.today():
        raise HTTPException(status_code=422, detail="Mark a change on the day it was made, not a future day.")
    if payload.changed_on < date.today() - timedelta(days=365):
        raise HTTPException(status_code=422, detail="Mark changes made within the last year.")
    product = await db.get(Product, payload.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    row = ListingChange(organization_id=current_user.organization_id, product_id=product.id, changed_on=payload.changed_on, what=payload.what,
                        note=(payload.note or "").strip() or None, created_by=current_user.user_id)
    db.add(row)
    await db.commit()
    return _change_out(row)


@router.delete("/changes/{change_id}", status_code=204, response_class=Response)
async def remove_change(
    change_id: uuid.UUID, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> Response:
    row = await db.get(ListingChange, change_id)  # RLS: another client's row is not found
    if row is None:
        raise HTTPException(status_code=404, detail="Change not found")
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)


@router.get("/flipkart-velocity", response_model=list[PhraseVelocity])
async def flipkart_velocity(product_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> list[PhraseVelocity]:
    """India: per phrase of the product (its own, then the ones it tracks), the top Flipkart listings with how fast each gathers ratings
    and climbs (app/flipkart.py), the client's own listing marked. A tracked phrase the client does not own shows only reads made after it
    started tracking it (app/rank_tracking.py)."""
    if settings.market != "IN":
        raise HTTPException(status_code=409, detail="Flipkart is read on the India server only.")
    product = await db.get(Product, product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    own = search_keyword(product)
    tracked = (await db.execute(select(TrackedKeyword.phrase).where(TrackedKeyword.product_id == product.id)
                                .order_by(TrackedKeyword.created_at))).scalars().all()
    after = await tracked_since(db, await readable_phrases(db))
    window = date.today() - timedelta(days=WINDOW_DAYS)
    return [await phrase_velocity(db, ph, max(window, after[ph] + timedelta(days=1)) if ph in after else window, product.flipkart_fsn)
            for ph in dict.fromkeys(p for p in [own, *tracked] if p)]


@router.post("/keywords", response_model=TrackedOut, status_code=201)
async def track(
    payload: TrackIn, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> TrackedOut:
    phrase = clean_phrase(payload.phrase)
    if len(phrase) < 2:
        raise HTTPException(status_code=422, detail="Enter a search phrase.")
    product = await db.get(Product, payload.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    existing = await db.scalar(select(TrackedKeyword).where(TrackedKeyword.product_id == product.id, TrackedKeyword.phrase == phrase))
    if existing is None:
        if (await db.scalar(select(func.count()).select_from(TrackedKeyword)) or 0) >= settings.tracked_keywords_per_org:
            raise HTTPException(status_code=409, detail=f"You track {settings.tracked_keywords_per_org} phrases already: remove one to add another.")
        existing = TrackedKeyword(organization_id=current_user.organization_id, product_id=product.id, phrase=phrase,
                                  tag=(payload.tag or "").strip() or None)
        db.add(existing)
        await db.commit()
    return TrackedOut(id=str(existing.id), product_id=str(existing.product_id), phrase=existing.phrase, tag=existing.tag)


@router.delete("/keywords/{tracked_id}", status_code=204, response_class=Response)
async def untrack(
    tracked_id: uuid.UUID, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> Response:
    row = await db.get(TrackedKeyword, tracked_id)  # RLS: another client's row is not found
    if row is None:
        raise HTTPException(status_code=404, detail="Not tracked")
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)


@router.post("/competitors", response_model=CompetitorOut, status_code=201)
async def add_competitor(
    payload: CompetitorIn, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> CompetitorOut:
    asin = payload.asin.strip().upper()
    if not ASIN.match(asin):
        raise HTTPException(status_code=422, detail="That is not an Amazon ASIN (10 characters, usually starting with B0).")
    product = await db.get(Product, payload.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if asin == asin_of(product):
        raise HTTPException(status_code=422, detail="That is this product's own ASIN.")
    existing = await db.scalar(select(TrackedCompetitor).where(TrackedCompetitor.product_id == product.id, TrackedCompetitor.asin == asin))
    if existing is None:
        if (await db.scalar(select(func.count()).select_from(TrackedCompetitor).where(TrackedCompetitor.product_id == product.id)) or 0) >= COMPETITORS_PER_PRODUCT:
            raise HTTPException(status_code=409, detail=f"A product can follow {COMPETITORS_PER_PRODUCT} competitors: remove one to add another.")
        existing = TrackedCompetitor(organization_id=current_user.organization_id, product_id=product.id, asin=asin,
                                     label=(payload.label or "").strip() or None)
        db.add(existing)
        await db.commit()
    return CompetitorOut(id=str(existing.id), product_id=str(existing.product_id), asin=existing.asin, label=existing.label)


@router.delete("/competitors/{competitor_id}", status_code=204, response_class=Response)
async def remove_competitor(
    competitor_id: uuid.UUID, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> Response:
    row = await db.get(TrackedCompetitor, competitor_id)  # RLS: another client's row is not found
    if row is None:
        raise HTTPException(status_code=404, detail="Not followed")
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)


@router.get("/events", response_model=list[EventOut])
async def events(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[EventOut]:
    """The rank changes of the last EVENTS_DAYS days, newest first (app/tasks/rank_events.py keeps them)."""
    rows = (await db.execute(select(RankEvent, Product.name).join(Product, Product.id == RankEvent.product_id)
                             .where(RankEvent.captured_on >= date.today() - timedelta(days=EVENTS_DAYS))
                             .order_by(RankEvent.captured_on.desc(), RankEvent.created_at.desc()).limit(100))).all()
    website = await _website(db, current_user)
    return [EventOut(id=str(e.id), product_id=str(e.product_id), phrase=e.phrase, kind=e.kind, surface=e.surface, captured_on=e.captured_on,
                     headline=headline(name, e, website), notify_status=e.notify_status) for e, name in rows]


@router.get("/export.csv")
async def export_csv(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Response:
    """Every tracked phrase's current reading, then each phrase's history, for the client's own listings and its competitors."""
    products, _, _ = await tracker(db, website=await _website(db, current_user))
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["product", "listing", "asin", "phrase", "tag", "captured_on", "organic_rank", "not_in_top", "sponsored_rank", "change_week",
                "monthly_searches", "status"])
    for p in products:
        product = await db.get(Product, uuid.UUID(p.product_id))
        for r in p.phrases:
            w.writerow([p.product, "yours", p.asin or "", r.phrase, r.tag or "", r.captured_on or "", r.rank or "",
                        r.depth if r.rank is None and r.depth else "", r.sponsored_rank or "", r.change if r.change is not None else "",
                        r.monthly_searches or "", r.status])
            for c in r.competitors:
                w.writerow([p.product, c.label or "competitor", c.asin, r.phrase, r.tag or "", r.captured_on or "", c.rank or "",
                            r.depth if c.rank is None and r.depth else "", c.sponsored_rank or "", c.change if c.change is not None else "",
                            r.monthly_searches or "", "competitor"])
            if (f := r.flipkart) is not None:  # India: the Flipkart listing under the same phrase, its FSN in the id column
                w.writerow([p.product, "yours on Flipkart", p.flipkart_fsn, r.phrase, r.tag or "", f.captured_on, f.rank or "",
                            f.depth if f.rank is None else "", "", f.change if f.change is not None else "", r.monthly_searches or "",
                            "flipkart_ranked" if f.rank is not None else "flipkart_not_found"])
            if (g := r.google) is not None:  # the client's website on Google under the same phrase, its link in the id column
                w.writerow([p.product, "your website on Google", g.url or "", r.phrase, r.tag or "", g.captured_on, g.rank or "",
                            g.depth if g.rank is None else "", "", g.change if g.change is not None else "", r.monthly_searches or "",
                            "google_ranked" if g.rank is not None else "google_not_found"])
            if r.status in ("ranked", "not_found") and product is not None:
                for pt in await history(db, product, r.phrase):
                    if pt.captured_on != r.captured_on:
                        w.writerow([p.product, "yours (history)", p.asin or "", r.phrase, r.tag or "", pt.captured_on, pt.rank or "",
                                    pt.depth if pt.rank is None else "", "", "", "", "organic" if pt.organic else "page place (ads counted)"])
    return Response(content=out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="rank-tracker-{date.today().isoformat()}.csv"'})
