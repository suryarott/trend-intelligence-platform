"""Discovery — searches that are rising next to the client's own products and market ideas.

Google's "rising related queries" are collected for every client phrase (the Google Trends collector, each
a signal "<query> is a rising search query related to <phrase>", see apps/ingestion-engine). They are public
Google numbers, the same for everyone; this page only picks the ones found under THIS client's phrases, so a
client never sees another client's phrases. Signals the relevance filter dropped (is_spam) are left out.

Per rising search:
  growth_pct   Google's own measure on the newest day it was seen, against the prior period. 5000 means
               "5,000% or more" (Google's "Breakout"); on a tiny base a big percentage is noise, so the
               page shows the number and how many days it was seen, and ranks by neither as a promise.
  new_words    what the search adds to the client's phrase ("eco friendly" in "best eco friendly yoga mat")
  in_catalogue those added words all appear in the names or descriptions of the client's products under THIS phrase
  shares_words the search has a word in common with the phrase. Without one it is almost always a brand, store or
               model ("petco" under "dog bowl"): 36 of the 38 such searches in the production data of 2026-10-07

Per phrase, `fast_sellers`: Amazon US listings that sell at least as much as the typical listing of the same search but have the fewest
reviews for it (app/fast_sellers.py), from the engine's newest snapshot of the phrase (app/connectors/amazon_products.py in the ingestion
engine), with Amazon's rounded sales figure from a snapshot at least 5 days earlier when there is one. Public marketplace data, the same
for every client, read only for the client's own phrases.

Per phrase, `buyers`: what the reviews of the phrase's best-selling Amazon listing say (app/sentiment.py, counted by app/tasks/sentiment.py from
the reviews the engine queues once an admin switches `amazon_reviews` on), and `amazon_rating`, the review-weighted star average of the
listings in the newest snapshot, which needs no extra purchase. Both describe "this kind of product", never the client's own product.
"""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.market_trend import search_keyword
from app.fast_sellers import pick_fast_sellers
from app.insights import social_readings
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, CreatorWatch, PhraseSentiment, Product, RawSignal
from app.query_relevance import parse_rising_query, shares_a_word, stem, stemmed_words
from app.sentiment import reading

router = APIRouter(prefix="/discovery", tags=["discovery"])

WINDOW_DAYS = 14
PER_PHRASE = 8
SNAPSHOT_DAYS = 21  # snapshots read back: enough for the newest and one at least 5 days older
MIN_GAP_DAYS = 5  # the earlier snapshot must be this much older for "was N a week ago" to mean something
SENTIMENT_DAYS = 90  # a buyer reading older than this is not shown
FILLER_WORDS = {"best", "the", "and", "for", "with", "how", "what", "near", "top"}  # not worth showing as "what is new"
RISING_TEXT = "%is a rising search query related to%"
CREATOR_ROSTER_VERSION = "creator-roster-2026-10-10.1"
PRODUCT_MENTION_CUE = re.compile(
    r"\b(?:bought|buying|using|tested|testing|reviewed|reviewing|unboxed|unboxing|"
    r"recommend(?:ing)?|loving|love|obsessed with|favorite)\s+(?:(?:the|this|my|our|a|an)\s+)?"
    r"([A-Za-z0-9][A-Za-z0-9&'’./+-]*(?:\s+[A-Za-z0-9][A-Za-z0-9&'’./+-]*){0,5})",
    re.IGNORECASE,
)
PRODUCT_MENTION_STOP = {"and", "but", "because", "when", "while", "that", "which", "for", "with", "from", "today", "yesterday", "now", "here", "there", "it", "they", "one", "product", "products", "thing", "things", "stuff"}


class RisingSearch(BaseModel):
    query: str
    growth_pct: int
    days_seen: int
    new_words: list[str]
    in_catalogue: bool
    shares_words: bool


class FastSeller(BaseModel):
    asin: str
    title: str
    price: float | None
    reviews: int
    bought_past_month: int  # Amazon's own figure, rounded
    bought_before: int | None  # the same listing's figure at least 5 days earlier, if we have it
    url: str
    image_url: str | None = None


class MarketplaceProduct(BaseModel):
    """A live Amazon result for one of the client's own catalog search phrases.

    This is a catalog-linked marketplace match, not a claim that the item is
    new, profitable, or trending. ``fast_seller`` is set only when the listing
    also clears the existing within-search sales/review benchmark.
    """

    asin: str
    title: str
    rank: int | None
    price: float | None
    reviews: int | None
    bought_past_month: int | None
    best_seller: bool
    amazon_choice: bool
    fast_seller: bool
    url: str
    image_url: str | None = None


class Buyers(BaseModel):
    reading: str  # Mostly positive | Mixed | Mostly negative | Not enough reviews yet
    reviews_read: int  # reviews about the product that were counted
    positive_pct: int | None  # None under 30 reviews
    negative_pct: int | None
    recent_stars: float | None  # the average stars of those recent reviews: often far from the listing's overall rating
    praise: list[str]
    complaints: list[str]
    measured_on: date
    url: str  # the listing whose reviews were read


class DiscoveryPhrase(BaseModel):
    phrase: str
    kind: str  # product (the client sells it) | idea (a market idea for their industries)
    products: list[str]
    searches: list[RisingSearch]
    marketplace_products: list[MarketplaceProduct]
    fast_sellers: list[FastSeller]
    amazon_checked: date | None  # the day of the Amazon snapshot the fast sellers come from
    amazon_rating: float | None = None  # review-weighted stars of the listings in that snapshot
    buyers: Buyers | None = None


class DiscoveryOut(BaseModel):
    tracked: int  # phrases looked at, including those with nothing rising yet
    phrases: list[DiscoveryPhrase]


class CreatorPost(BaseModel):
    platform: str
    creator: str
    creator_key: str
    followed: bool
    handle: str | None
    profile_url: str | None
    post_url: str | None
    post_text: str
    niche: str | None
    products: list[str]
    followers: int | None
    views: int | None
    engagement: int | None
    posts_seen: int
    published_at: datetime | None
    seen_at: datetime | None


class CreatorProductEvidence(BaseModel):
    platform: str
    creator: str
    search_query: str | None
    post_url: str
    post_text: str
    views: int | None
    engagement: int | None
    followers: int | None
    seen_at: datetime | None


class CreatorProductLead(BaseModel):
    product_phrase: str
    mentions: int
    evidence: list[CreatorProductEvidence]


class CreatorDiscoveryOut(BaseModel):
    tracked_phrases: int
    creators: list[CreatorPost]
    product_leads: list[CreatorProductLead] = Field(default_factory=list)


class CreatorFollowRequest(BaseModel):
    platform: str = Field(pattern="^(TikTok|YouTube)$")
    creator_key: str = Field(min_length=1, max_length=160)
    creator_name: str = Field(min_length=1, max_length=200)
    profile_url: str | None = Field(default=None, max_length=500)


class CreatorFollowResponse(BaseModel):
    platform: str
    creator_key: str
    creator_name: str
    profile_url: str | None


@router.get("", response_model=DiscoveryOut)
async def discovery(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DiscoveryOut:
    """Rising searches of the last 14 days under each of the client's phrases, newest growth first."""
    return await discovery_for_client(db)


class ViralProduct(BaseModel):
    """Measured attention for one of the client's phrases: no score and no verdict (app/virality.py says why)."""

    phrase: str
    kind: str  # product (they sell it) | idea (a market idea for their industries)
    products: list[str]
    views_per_day: float | None  # median views a day of the fastest recent videos
    videos: int
    reach_rank: int | None  # where views a day ranks among every phrase with videos ("4th of 19")
    reach_of: int | None
    vs_size: float | None  # views a day against what a topic of this many searches usually gets
    social_growth_pct: dict[str, float]  # weekly change in hashtag posts, per platform
    next_count_on: date | None  # one count so far: when growth can first be measured
    amazon: FastSeller | None  # the fast seller whose monthly sales grew most since a snapshot 5+ days earlier (only if they grew)


class ViralOut(BaseModel):
    tracked: int
    products: list[ViralProduct]


@router.get("/viral", response_model=ViralOut)
async def viral_products(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ViralOut:
    """The client's phrases (products and market ideas) by measured social growth, then by views a day, with Amazon sales growth beside."""
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    phrases: dict[str, dict] = {}
    for p in sorted(products, key=lambda p: p.status != "active"):
        if keyword := search_keyword(p):
            phrases.setdefault(keyword, {"kind": "product" if p.status == "active" else "idea", "products": []})["products"].append(p.name)
    socials = await social_readings(db, list(phrases), datetime.now(timezone.utc))
    amazon = _fast_sellers(await _snapshots(db, list(phrases)))
    out = []
    for phrase, entry in phrases.items():
        reach, momentum = socials[phrase]["reach"], socials[phrase]["momentum"]
        movers = [f for f in amazon.get(phrase, (None, []))[1] if f.bought_before and f.bought_past_month > f.bought_before]  # selling more
        best = max(movers, key=lambda f: f.bought_past_month / f.bought_before, default=None)
        if reach["views_per_day"] is None and not momentum["growth_pct"] and best is None:
            continue
        out.append(ViralProduct(
            phrase=phrase, kind=entry["kind"], products=sorted(set(entry["products"])), views_per_day=reach["views_per_day"],
            videos=reach["videos"], reach_rank=reach["rank"], reach_of=reach["of"] if reach["rank"] else None,
            vs_size=reach["vs_size"]["times"] if reach["vs_size"] else None, social_growth_pct=momentum["growth_pct"],
            next_count_on=momentum["next_count_on"], amazon=best,
        ))
    out.sort(key=lambda v: (-max(v.social_growth_pct.values(), default=float("-inf")), -(v.views_per_day or 0), v.phrase))
    return ViralOut(tracked=len(phrases), products=out)


@router.get("/creators", response_model=CreatorDiscoveryOut)
async def creator_discovery(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CreatorDiscoveryOut:
    """Recent catalog search results plus posts from the public creator roster feed.

    Creator identities come from the source post (TikTok handle in its URL,
    YouTube channel name in its title). Roster searches are search hits, not
    verified profile monitoring. Candidate product phrases are returned only
    when the post text contains a product-promotion cue, with source evidence.
    """
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    phrase_products: dict[str, list[Product]] = defaultdict(list)
    for product in products:
        phrase = search_keyword(product)
        if phrase:
            phrase_products[phrase].append(product)
    since = datetime.now(timezone.utc) - timedelta(days=30)
    seen_at = func.coalesce(RawSignal.observed_at, RawSignal.ingested_at)
    rows = (await db.execute(
        select(RawSignal.source, RawSignal.raw_text, RawSignal.url, RawSignal.query, RawSignal.metrics,
               RawSignal.engagement, RawSignal.published_at, seen_at, RawSignal.query_set_version)
        .where(
            RawSignal.source.in_(("apify_tiktok", "apify_youtube")),
            RawSignal.is_spam.is_(False),
            ((RawSignal.query.in_(phrase_products)) | (RawSignal.query_set_version == CREATOR_ROSTER_VERSION)),
            RawSignal.url.is_not(None),
            seen_at >= since,
        )
        .order_by(seen_at.desc())
        .limit(1000)
    )).all()

    watched_rows = (await db.execute(select(CreatorWatch))).scalars().all()
    watched = {(row.platform, row.creator_key.casefold()): row for row in watched_rows}
    creators: dict[tuple[str, str], dict] = {}
    catalog_names = {_normalize_product_name(product.name) for product in products}
    product_evidence: dict[str, list[CreatorProductEvidence]] = defaultdict(list)
    for source, text, url, query, metrics, engagement, published_at, observed, query_set_version in rows:
        metrics = metrics if isinstance(metrics, dict) else {}
        if source == "apify_tiktok":
            found = re.search(r"/\@([A-Za-z0-9._-]+)(?:/|$)", url or "")
            if not found:
                continue
            handle = found.group(1)
            name, platform, profile_url = f"@{handle}", "TikTok", f"https://www.tiktok.com/@{handle}"
            post_text = re.sub(r"^TikTok:\s*", "", text or "").strip()
        else:
            found = re.match(r"YouTube\s*\(([^)]+)\):\s*(.*)", text or "", flags=re.IGNORECASE)
            if not found:
                continue
            name, platform, handle, profile_url = found.group(1).strip(), "YouTube", None, None
            post_text = found.group(2).strip()

        key = (platform, name.casefold())
        creator_key = handle.casefold() if handle else name.casefold()
        is_roster_result = query_set_version == CREATOR_ROSTER_VERSION
        # The supplied roster has no TikTok profile URLs. TikTok keyword
        # results can mention a roster name while belonging to an unrelated
        # account, so don't present them as verified roster creators. A
        # YouTube channel name must be represented in the exact search seed.
        verified_roster_creator = (
            not is_roster_result
            or (platform == "YouTube" and _creator_matches_search(name, query or ""))
        )
        product_rows = phrase_products.get(query or "", []) if not is_roster_result else []
        product_names = [p.name for p in product_rows]
        categories = sorted({p.category for p in product_rows if p.category})
        if verified_roster_creator:
            entry = creators.setdefault(key, {
                "platform": platform, "creator": name, "creator_key": creator_key,
                "followed": (platform, creator_key) in watched, "handle": handle, "profile_url": profile_url,
                "post_url": url, "post_text": post_text[:500], "niche": ", ".join(categories) or None,
                "products": set(), "followers": None, "views": None, "engagement": None,
                "published_at": None, "seen_at": observed, "posts": 0,
            })
            entry["products"].update(product_names)
            entry["posts"] += 1
            entry["followers"] = max(entry["followers"] or 0, metrics.get("followers") or 0) or None
            entry["views"] = max(entry["views"] or 0, metrics.get("views") or 0) or None
            entry["engagement"] = max(entry["engagement"] or 0, engagement or 0) or None
            if published_at and (entry["published_at"] is None or published_at > entry["published_at"]):
                entry["published_at"] = published_at
                entry["post_url"] = url
                entry["post_text"] = post_text[:500]
                entry["seen_at"] = observed

        if is_roster_result:
            for candidate in _product_phrases_from_post(post_text):
                if _normalize_product_name(candidate) in catalog_names:
                    continue
                product_evidence[candidate.casefold()].append(CreatorProductEvidence(
                    platform=platform, creator=name, search_query=query, post_url=url,
                    post_text=post_text[:500], views=metrics.get("views"), engagement=engagement,
                    followers=metrics.get("followers"), seen_at=observed,
                ))

    for watch in watched_rows:
        key = (watch.platform, watch.creator_key.casefold())
        if key not in creators:
            creators[key] = {
                "platform": watch.platform, "creator": watch.creator_name, "creator_key": watch.creator_key,
                "followed": True, "handle": f"@{watch.creator_key}" if watch.platform == "TikTok" else None,
                "profile_url": watch.profile_url, "post_url": None, "post_text": "No matching posts found in the last 30 days.",
                "niche": None, "products": set(), "followers": None, "views": None, "engagement": None,
                "published_at": None, "seen_at": None, "posts": 0,
            }

    ranked = sorted(creators.values(), key=lambda row: (row["followers"] or 0, row["views"] or 0, row["engagement"] or 0), reverse=True)
    result = []
    for row in ranked[:50]:
        row["products"] = sorted(row["products"])
        row["posts_seen"] = row.pop("posts")
        result.append(CreatorPost(**row))
    product_leads = [
        CreatorProductLead(product_phrase=key.title(), mentions=len(evidence), evidence=evidence[:5])
        for key, evidence in sorted(product_evidence.items(), key=lambda item: (-len(item[1]), item[0]))
    ]
    return CreatorDiscoveryOut(tracked_phrases=len(phrase_products), creators=result, product_leads=product_leads[:30])


def _normalize_product_name(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def _creator_matches_search(creator: str, search_query: str) -> bool:
    creator_words = set(re.findall(r"[a-z0-9]+", creator.casefold()))
    query_words = set(re.findall(r"[a-z0-9]+", search_query.casefold()))
    return bool(creator_words) and creator_words.issubset(query_words)


def _product_phrases_from_post(text: str) -> list[str]:
    """Extract short post wording after explicit product-promotion cues.

    This is deliberately evidence extraction, not an LLM-generated product
    guess; the UI links every phrase to the exact post it came from.
    """
    found: list[str] = []
    for match in PRODUCT_MENTION_CUE.finditer(text):
        phrase = re.sub(r"[\s,;:!?]+$", "", match.group(1)).strip(" .-—")
        words = phrase.split()
        while words and words[0].casefold() in {"the", "this", "my", "our", "a", "an"}:
            words.pop(0)
        words = words[:5]
        for index, word in enumerate(words):
            if word.casefold().strip(".,!?;:") in PRODUCT_MENTION_STOP:
                words = words[:index]
                break
        while words and words[-1].casefold().strip(".,!?;:") in PRODUCT_MENTION_STOP:
            words.pop()
        phrase = " ".join(words).strip(" .-—")
        if len(phrase) < 4 or not phrase or phrase.casefold() in PRODUCT_MENTION_STOP:
            continue
        if phrase.casefold() not in {value.casefold() for value in found}:
            found.append(phrase)
    return found


@router.put("/creators/follow", response_model=CreatorFollowResponse)
async def follow_creator(
    payload: CreatorFollowRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CreatorFollowResponse:
    """Save a public creator in this client's watch list."""
    key = payload.creator_key.strip().lstrip("@").casefold()
    name = payload.creator_name.strip()
    profile_url = payload.profile_url
    if not key or not name:
        raise HTTPException(status_code=422, detail="Creator name and profile are required.")
    if payload.platform == "TikTok" and (not profile_url or not re.fullmatch(r"https://www\.tiktok\.com/@[A-Za-z0-9._-]+/?", profile_url)):
        raise HTTPException(status_code=422, detail="Enter a public TikTok profile URL.")
    existing = await db.scalar(select(CreatorWatch).where(CreatorWatch.platform == payload.platform, CreatorWatch.creator_key == key))
    if existing is None:
        existing = CreatorWatch(
            organization_id=current_user.organization_id, platform=payload.platform, creator_key=key,
            creator_name=name, profile_url=profile_url,
        )
        db.add(existing)
        await db.commit()
    return CreatorFollowResponse(platform=existing.platform, creator_key=existing.creator_key,
                                 creator_name=existing.creator_name, profile_url=existing.profile_url)


@router.delete("/creators/follow", status_code=204)
async def unfollow_creator(
    platform: str = Query(pattern="^(TikTok|YouTube)$"),
    creator_key: str = Query(min_length=1, max_length=160),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    key = creator_key.strip().lstrip("@").casefold()
    await db.execute(delete(CreatorWatch).where(CreatorWatch.platform == platform, CreatorWatch.creator_key == key))
    await db.commit()


async def discovery_for_client(db: AsyncSession) -> DiscoveryOut:
    """The same for any session with the tenant already set (the weekly digest uses it too)."""
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    phrases: dict[str, dict] = {}
    own_words: dict[str, set[str]] = defaultdict(set)  # phrase -> words of the client's products under it
    for p in sorted(products, key=lambda p: p.status != "active"):  # own products first, so a shared phrase counts as theirs
        keyword = search_keyword(p)
        if not keyword:
            continue
        entry = phrases.setdefault(keyword, {"kind": "product" if p.status == "active" else "idea", "products": []})
        entry["products"].append(p.name)
        if p.status == "active":
            own_words[keyword] |= stemmed_words(f"{p.name} {p.description or ''}")

    since = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
    seen_on = func.date(func.coalesce(RawSignal.observed_at, RawSignal.ingested_at))
    rows = (
        await db.execute(
            select(RawSignal.query, RawSignal.raw_text, seen_on).where(
                RawSignal.source == "google_trends",
                RawSignal.is_spam.is_(False),
                RawSignal.query.in_(phrases),
                RawSignal.raw_text.like(RISING_TEXT),
                func.coalesce(RawSignal.observed_at, RawSignal.ingested_at) >= since,
            )
        )
    ).all()

    growth_by_day: dict[tuple[str, str], dict[date, int]] = defaultdict(dict)  # (phrase, search) -> day -> growth
    for phrase, text, day in rows:
        parsed = parse_rising_query(text)
        if parsed and parsed[1] == phrase:
            growth_by_day[(phrase, parsed[0])][day] = parsed[2]

    found: dict[str, list[RisingSearch]] = defaultdict(list)
    for (phrase, query), days in growth_by_day.items():
        in_phrase = stemmed_words(phrase)
        new_words = [  # as typed, in the order typed
            w for w in dict.fromkeys(re.findall(r"[a-z0-9]+", query.lower()))
            if len(w) >= 3 and stem(w) not in in_phrase and w not in FILLER_WORDS
        ]
        found[phrase].append(
            RisingSearch(
                query=query, growth_pct=days[max(days)], days_seen=len(days), new_words=new_words,
                in_catalogue=bool(new_words) and all(stem(w) in own_words[phrase] for w in new_words),
                shares_words=shares_a_word(query, phrase),
            )
        )
    snapshots = await _snapshots(db, list(phrases))
    amazon = _fast_sellers(snapshots)
    marketplace = _marketplace_products(snapshots, amazon)
    ratings = _listing_ratings(snapshots)
    buyers = await _buyers(db, list(phrases))
    out = [
        DiscoveryPhrase(
            phrase=phrase, kind=phrases[phrase]["kind"], products=sorted(set(phrases[phrase]["products"])),
            searches=sorted(found.get(phrase, []), key=lambda s: (-s.growth_pct, s.query))[:PER_PHRASE],
            marketplace_products=marketplace.get(phrase, []),
            fast_sellers=amazon[phrase][1] if phrase in amazon else [], amazon_checked=amazon[phrase][0] if phrase in amazon else None,
            amazon_rating=ratings.get(phrase), buyers=buyers.get(phrase),
        )
        for phrase in phrases
        if found.get(phrase) or marketplace.get(phrase) or phrase in buyers
    ]
    out.sort(key=lambda d: (d.kind != "product", -max((s.growth_pct for s in d.searches), default=0), d.phrase))
    return DiscoveryOut(tracked=len(phrases), phrases=out)


async def _snapshots(db: AsyncSession, phrases: list[str]) -> dict[str, dict[date, list]]:
    """{phrase: {day: its Amazon listings}} for the last SNAPSHOT_DAYS days."""
    snap = AmazonListingSnapshot
    rows = (await db.execute(select(snap).where(snap.phrase.in_(phrases), snap.captured_on >= date.today() - timedelta(days=SNAPSHOT_DAYS)))).scalars().all()
    by_phrase: dict[str, dict[date, list]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_phrase[r.phrase][r.captured_on].append(r)
    return by_phrase


def _listing_ratings(by_phrase: dict[str, dict[date, list]]) -> dict[str, float]:
    """{phrase: stars averaged over the listings of its newest snapshot, weighted by each listing's review count}."""
    out: dict[str, float] = {}
    for phrase, days in by_phrase.items():
        rated = [(float(r.rating), r.reviews) for r in days[max(days)] if r.rating is not None and r.reviews]
        if rated:
            out[phrase] = round(sum(stars * n for stars, n in rated) / sum(n for _, n in rated), 1)
    return out


def _marketplace_products(
    by_phrase: dict[str, dict[date, list]],
    fast_sellers: dict[str, tuple[date, list[FastSeller]]],
) -> dict[str, list[MarketplaceProduct]]:
    """Use every latest Amazon search snapshot, not only searches with 10+ rated listings.

    The fast-seller signal keeps its stricter sample-size rule. This separate
    list lets clients inspect the actual marketplace results while preserving
    that distinction in the response and UI.
    """
    out: dict[str, list[MarketplaceProduct]] = {}
    for phrase, days in by_phrase.items():
        newest = max(days)
        fast_asins = {
            item.asin for item in fast_sellers.get(phrase, (None, []))[1]
        }
        rows = sorted(days[newest], key=lambda row: (row.rank is None, row.rank or 0))
        out[phrase] = [
            MarketplaceProduct(
                asin=row.asin,
                title=row.title or "Untitled Amazon listing",
                rank=row.rank,
                price=None if row.price is None else float(row.price),
                reviews=row.reviews,
                bought_past_month=row.bought_past_month,
                best_seller=bool(row.best_seller),
                amazon_choice=bool(row.amazon_choice),
                fast_seller=row.asin in fast_asins,
                url=f"https://www.amazon.com/dp/{row.asin}", image_url=row.image_url,
            )
            for row in rows[:8]
            if row.title
        ]
    return out


async def _buyers(db: AsyncSession, phrases: list[str]) -> dict[str, Buyers]:
    """{phrase: what its newest buyer reading says} for the phrases that have one from the last SENTIMENT_DAYS days."""
    rows = (
        await db.execute(
            select(PhraseSentiment).where(PhraseSentiment.phrase.in_(phrases), PhraseSentiment.measured_on >= date.today() - timedelta(days=SENTIMENT_DAYS))
        )
    ).scalars().all()
    newest: dict[str, PhraseSentiment] = {}
    for r in sorted(rows, key=lambda r: r.measured_on):
        newest[r.phrase] = r
    out: dict[str, Buyers] = {}
    for phrase, r in newest.items():
        words, positive_pct, negative_pct = reading(r.positive, r.negative, r.neutral)
        out[phrase] = Buyers(
            reading=words, reviews_read=r.positive + r.negative + r.neutral, positive_pct=positive_pct, negative_pct=negative_pct,
            recent_stars=None if r.avg_stars is None else float(r.avg_stars),
            praise=list(r.praise or []), complaints=list(r.complaints or []), measured_on=r.measured_on, url=f"https://www.amazon.com/dp/{r.asin}",
        )
    return out


def _fast_sellers(by_phrase: dict[str, dict[date, list]]) -> dict[str, tuple[date, list[FastSeller]]]:
    """{phrase: (day of its newest snapshot, its fast sellers)} for the phrases whose newest snapshot has any."""
    out: dict[str, tuple[date, list[FastSeller]]] = {}
    for phrase, days in by_phrase.items():
        newest = max(days)
        earlier = [d for d in days if (newest - d).days >= MIN_GAP_DAYS]
        previous = {r.asin: r.bought_past_month for r in days[max(earlier)]} if earlier else {}
        picked = pick_fast_sellers(
            [{"asin": r.asin, "title": r.title or "", "price": None if r.price is None else float(r.price), "reviews": r.reviews, "bought": r.bought_past_month} for r in days[newest]],
            previous,
        )
        if picked:
            images = {r.asin: r.image_url for r in days[newest]}
            out[phrase] = (newest, [
                FastSeller(asin=p["asin"], title=p["title"], price=p["price"], reviews=p["reviews"], bought_past_month=p["bought"],
                           bought_before=p["bought_before"], url=f"https://www.amazon.com/dp/{p['asin']}", image_url=images.get(p["asin"]))
                for p in picked
            ])
    return out
