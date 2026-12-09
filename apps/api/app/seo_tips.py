"""Ranking suggestions for the rank tracker (tier 1: free, from data already collected). Amazon: backend search terms, ads against organic
place, a listing missing for its own phrase. Google: phrases just off page 1, the wrong page ranking or two pages competing, and what kind
of page wins the phrase.

Neither Amazon nor Google publishes how it ranks: each suggestion says what the data shows and what to try, never "do this and you will
rank". The listing-change log (app/page1.py) is how a client sees whether a change worked.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from pydantic import BaseModel
from sqlalchemy import select

from app.listing_keywords import STOPWORDS, _TOKEN, _fold, read_since
from app.models import AmazonListingSnapshot as S

QUICK_WIN = (11, 30)  # Google places just off page 1
ADS_HEAVY = 6  # ads on an Amazon page that make organic reach hard
TOP_ORGANIC = 3  # an organic place this high may not need an ad on top
NOT_PRODUCT_WINS = 6  # of Google's top 10: marketplaces, review articles and forums that leave little room for a product page
SEARCH_TERMS_BYTES = 249  # Amazon's backend search terms limit is 250 bytes (US)
MARKETPLACES = {"amazon", "ebay", "walmart", "etsy", "target", "flipkart", "aliexpress", "temu", "wayfair", "bestbuy", "homedepot", "lowes",
                "costco", "myntra", "meesho", "snapdeal", "ajio", "nykaa", "jiomart", "tatacliq"}
FORUMS = {"reddit", "quora", "youtube", "pinterest", "tiktok", "facebook", "instagram"}
# ponytail: a title word test, not a page classifier; a brand's own "best sellers" page counts as an article
REVIEW_TITLE = re.compile(r"\b(best|review|reviews|reviewed|tested|top \d+|\d+ best|vs\.?|versus|compared|guide|buying)\b", re.I)
CLAIMS = {"best", "top", "cheap", "cheapest", "sale", "new", "free", "amazing", "discount", "offer", "deal", "deals"}  # Amazon forbids these in search terms
BLOG_PATH = re.compile(r"/(blogs?|news|articles?|journal|stories|guides?)(/|$)", re.I)


class Tip(BaseModel):
    kind: str  # amazon_missing | amazon_ads_heavy | amazon_ad_overlap | google_quick_win | google_wrong_page | google_competing | google_page_mix
    surface: str  # amazon | google
    phrase: str
    priority: int  # 1 first
    volume: int | None = None  # monthly searches, to order tips of the same priority
    text: str


def _tokens(text: str | None) -> list[str]:
    return [t for t in _TOKEN.findall((text or "").lower()) if t not in STOPWORDS and not t.isdigit()]


def page_kind(domain: str, title: str | None) -> str:
    """marketplace | forum | article | other (a shop, a brand, anything else) for one Google result."""
    labels = set(domain.lower().split("."))
    if labels & MARKETPLACES:
        return "marketplace"
    if labels & FORUMS:
        return "forum"
    return "article" if REVIEW_TITLE.search(title or "") else "other"


def _page_word(url: str) -> str | None:
    path = urlparse(url).path or "/"
    if path in ("", "/"):
        return "homepage"
    if BLOG_PATH.search(path):
        return "blog post"
    return None


def tips_for(r, title: str | None) -> list[Tip]:
    """The suggestions for one tracked phrase (a rank_tracking.TrackedRank) and the client's live Amazon title."""
    out: list[Tip] = []
    phrase, volume = r.phrase, r.monthly_searches
    searches = f", {volume:,} searches a month" if volume else ""

    if r.tracked_id is None and r.status == "not_found":
        have = {_fold(t) for t in _tokens(title)}
        missing = [t for t in dict.fromkeys(_tokens(phrase)) if _fold(t) not in have]
        why = (f"“{' '.join(missing)}” {'is' if len(missing) == 1 else 'are'} missing from the title" if missing and title
               else "the title has the phrase's words, so check the listing is active, in stock and in the right category")
        out.append(Tip(kind="amazon_missing", surface="amazon", phrase=phrase, priority=1, volume=volume,
                       text=f"Not in Amazon's top {r.depth} for its own phrase “{phrase}”: Amazon may not be matching the listing to this search; {why}."))
    if r.status in ("ranked", "not_found") and (r.sponsored_slots or 0) >= ADS_HEAVY and not r.sponsored_rank and (r.rank is None or r.rank > 10):
        out.append(Tip(kind="amazon_ads_heavy", surface="amazon", phrase=phrase, priority=2, volume=volume,
                       text=f"{r.sponsored_slots} ads on Amazon's page 1 for “{phrase}”: organic reach is limited here, so Sponsored Products are the "
                            "faster way onto page 1."))
    if r.rank is not None and r.rank <= TOP_ORGANIC and r.sponsored_rank:
        out.append(Tip(kind="amazon_ad_overlap", surface="amazon", phrase=phrase, priority=3, volume=volume,
                       text=f"#{r.rank} organically on Amazon for “{phrase}” and also paying for ad #{r.sponsored_rank}: try pausing the ad on this "
                            "phrase for a week and watch whether sales hold."))

    g = r.google
    if g is None:
        return out
    if g.rank is not None and QUICK_WIN[0] <= g.rank <= QUICK_WIN[1]:
        out.append(Tip(kind="google_quick_win", surface="google", phrase=phrase, priority=2, volume=volume,
                       text=f"Google page {(g.rank - 1) // 10 + 1} (#{g.rank}) for “{phrase}”{searches}: close to page 1, so improving "
                            f"{urlparse(g.url).path if g.url else 'the ranking page'} for this phrase is a quick win."))
    if g.url and (word := _page_word(g.url)):
        out.append(Tip(kind="google_wrong_page", surface="google", phrase=phrase, priority=2, volume=volume,
                       text=f"Google ranks your {word} for “{phrase}”, not a product page: make the product page target the phrase (title, "
                            f"heading, description) and link to it from the {word} with the phrase as the link text."))
    if len(g.own_urls) >= 2:
        pages = ", ".join(urlparse(u).path or "/" for u in g.own_urls[:3])
        out.append(Tip(kind="google_competing", surface="google", phrase=phrase, priority=3, volume=volume,
                       text=f"{len(g.own_urls)} of your pages compete for “{phrase}” on Google ({pages}): pick one to target it and link the others to it."))
    kinds = [page_kind(t.domain, t.title) for t in g.top]
    taken = [t.domain for t, k in zip(g.top, kinds) if k != "other"]
    if len(taken) >= NOT_PRODUCT_WINS and (g.rank is None or g.rank > 10):
        mix = ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k in ("article", "marketplace", "forum") if (n := kinds.count(k)))
        names = ", ".join(dict.fromkeys(d.removeprefix("www.") for d in taken))
        out.append(Tip(kind="google_page_mix", surface="google", phrase=phrase, priority=4, volume=volume,
                       text=f"Google's top 10 for “{phrase}” is mostly not shop pages ({mix}): a product page rarely breaks in. A buying guide on "
                            f"your site, or getting listed on the pages that rank ({names}), is the likelier way in."))
    return out


def ordered(tips: list[Tip]) -> list[Tip]:
    return sorted(tips, key=lambda t: (t.priority, -(t.volume or 0), t.phrase))


class SearchTerms(BaseModel):
    terms: str  # ready to paste into Seller Central's "Search terms" (backend keywords)
    words: list[str]
    bytes: int
    phrases: list[str]  # the phrases the words came from


def backend_terms(title: str | None, keywords: list[tuple[str, int | None]], related: list[str], titles: list[str],
                  limit: int = SEARCH_TERMS_BYTES) -> tuple[str, list[str]]:
    """Words shoppers search that the title does not have, most searched first, each once, within Amazon's byte limit. `keywords` =
    (keyword, monthly searches); `related` = Amazon's related searches; `titles` = the listings' titles on the phrase's newest read.
    Amazon forbids other brands' names: searches are full of them ("nike recovery slides") and there is no brand field, so a word is kept
    only when some listing's title uses it and no title starts with it."""
    # ponytail: listing titles mostly leave the brand out, so "used in a title, never first" filters brands; a real brand list if one slips through
    used = {_fold(t) for x in titles for t in _tokens(x)}
    have = {_fold(t) for t in _tokens(title)}
    picked: list[str] = []
    seen = have | {_fold(b) for b in brand_words(titles)} | CLAIMS
    size = 0
    for text in [k for k, _ in sorted(keywords, key=lambda kv: -(kv[1] or 0))] + related:
        for t in _tokens(text):
            f = _fold(t)
            if f in seen or f not in used:
                continue
            add = len(t.encode()) + (1 if picked else 0)
            if size + add > limit:
                continue
            seen.add(f)
            picked.append(t)
            size += add
    return " ".join(picked), picked


def brand_words(top_titles: list[str]) -> set[str]:
    """The first word of each top listing's title: on Amazon that is nearly always the brand."""
    # ponytail: first-word heuristic; a brand list per category if it lets brands through or drops real words
    return {toks[0] for t in top_titles if (toks := _TOKEN.findall(t.lower()))}


async def live_titles(db, asins: set[str]) -> dict[str, str]:
    """{asin: its title as Amazon last showed it in a saved search} for the client's own listings."""
    if not asins:
        return {}
    rows = (await db.execute(select(S.asin, S.title).where(S.asin.in_(asins), S.title.isnot(None), S.captured_on >= read_since(None))
                             .order_by(S.asin, S.captured_on.desc()).distinct(S.asin))).all()
    return dict(rows)
