"""Google rank tracker (docs/SEO_RANK_PLAN.md, part B): where the client's own website ranks in Google's organic results for its phrases.

Read from google_serp_snapshots, which the ingestion engine fills from DataForSEO's SERP API (connectors/google_serp.py) for the phrases of
the clients that set their website, weekly and only while the paid Admin switch `google_rank_tracker` is on. One location per market (the
country), desktop: a sample of what searchers there see, not every searcher's page.

The same privacy rules as the Amazon rank tracker (app/rank_tracking.py): a client reads only its own phrases and the phrases it tracks,
and a tracked phrase only from reads made after it started tracking it, so it never learns what another client follows.

The client's place is the best organic result on its domain or a subdomain of it (`www.` ignored): `shop.example.com` counts for
example.com, `example.com.evil.net` and `notexample.com` do not. Not found is "not in the top N", never rank 0. `position` is the place on
the whole page: AI overviews, shopping blocks and the like push organic result 1 down, so it is shown next to the organic rank.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select

from app.models import GoogleSerpSnapshot

DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
TOP_SHOWN = 10  # Google's page 1
G = GoogleSerpSnapshot


def normalize_domain(raw: str | None) -> str | None:
    """`https://www.Example.com/shop?x=1` -> `example.com`; None when it is not a domain (no dot, spaces, an e-mail address ...)."""
    text = str(raw or "").strip().lower()
    if not text or "@" in text or " " in text:
        return None
    text = text.split("://", 1)[-1]
    text = re.split(r"[/?#]", text, maxsplit=1)[0].split(":", 1)[0].strip(".")
    if text.startswith("www."):
        text = text[4:]
    return text if len(text) <= 253 and DOMAIN.fullmatch(text) else None


def matches(domain: str, own: str) -> bool:
    d = domain.lower().strip(".")
    if d.startswith("www."):
        d = d[4:]
    return d == own or d.endswith("." + own)


@dataclass
class Reading:
    depth: int
    results: list[dict]
    features: list[str]


class TopResult(BaseModel):
    domain: str
    title: str | None = None


class GoogleRank(BaseModel):
    status: str  # ranked | not_found (read, the site is not in the top `depth`)
    captured_on: date
    rank: int | None  # the place among organic results
    position: int | None  # the place on the whole page
    url: str | None
    depth: int
    before_on: date | None = None
    rank_before: int | None = None
    change: int | None = None  # places moved up (positive) or down since about a week before; None when either reading has no place
    features: list[str] = []
    own_urls: list[str] = []  # every result of the client's site on the newest read, best first (two or more: its pages compete)
    top: list[TopResult] = []  # Google's page 1 on the newest read, for app/seo_tips.py


def place(results: list[dict], own: str) -> dict | None:
    """The client's best organic result in one reading."""
    return next((r for r in sorted(results, key=lambda r: r.get("rank") or 10**6) if matches(str(r.get("domain") or ""), own)), None)


def google_rank(days: dict[date, Reading] | None, own: str, gap_days: int) -> GoogleRank | None:
    """The newest reading of a phrase against the newest one at least `gap_days` older. None when the phrase has not been read."""
    if not days:
        return None
    newest = max(days)
    before_on = max((d for d in days if d <= newest - timedelta(days=gap_days)), default=None)
    now = place(days[newest].results, own)
    then = place(days[before_on].results, own) if before_on else None
    rank, rank_before = (now or {}).get("rank"), (then or {}).get("rank")
    return GoogleRank(
        status="ranked" if now else "not_found", captured_on=newest, rank=rank, position=(now or {}).get("position"), url=(now or {}).get("url"),
        depth=days[newest].depth, before_on=before_on, rank_before=rank_before,
        change=rank_before - rank if rank is not None and rank_before is not None else None, features=days[newest].features,
        own_urls=list(dict.fromkeys(r["url"] for r in sorted(days[newest].results, key=lambda r: r.get("rank") or 10**6)
                                    if r.get("url") and matches(str(r.get("domain") or ""), own))),
        top=[TopResult(domain=str(r.get("domain") or ""), title=r.get("title"))
             for r in sorted(days[newest].results, key=lambda r: r.get("rank") or 10**6)[:TOP_SHOWN]],
    )


async def readings(db, phrases: list[str], since: date, since_by_phrase: dict[str, date] | None = None) -> dict[str, dict[date, Reading]]:
    """{phrase: {day: reading}} from `since`, without a tracked phrase's reads made on or before the day the client started tracking it."""
    if not phrases:
        return {}
    rows = (await db.execute(select(G).where(G.phrase.in_(phrases), G.captured_on >= since))).scalars().all()
    out: dict[str, dict[date, Reading]] = defaultdict(dict)
    for r in rows:
        started = (since_by_phrase or {}).get(r.phrase)
        if started is None or r.captured_on > started:
            out[r.phrase][r.captured_on] = Reading(depth=r.depth, results=list(r.results or []), features=list(r.features or []))
    return out


class GoogleResultOut(BaseModel):
    rank: int
    position: int | None
    domain: str
    url: str | None
    title: str | None
    mine: bool


class GoogleTop(BaseModel):
    phrase: str
    captured_on: date | None  # None: not read yet
    depth: int | None
    features: list[str]
    results: list[GoogleResultOut]  # Google's page 1 (organic)
    mine: GoogleResultOut | None  # the client's own best result, also when it is below page 1


async def top(db, phrase: str, own: str | None, after: date | None = None) -> GoogleTop:
    """Who ranks on Google's page 1 for `phrase` on its newest read (after `after`: see the module note), the client's site marked."""
    q = select(func.max(G.captured_on)).where(G.phrase == phrase)
    newest = await db.scalar(q.where(G.captured_on > after) if after else q)
    if newest is None:
        return GoogleTop(phrase=phrase, captured_on=None, depth=None, features=[], results=[], mine=None)
    row = await db.get(G, (newest, phrase))
    out = [GoogleResultOut(rank=r["rank"], position=r.get("position"), domain=r["domain"], url=r.get("url"), title=r.get("title"),
                           mine=bool(own) and matches(r["domain"], own)) for r in sorted(row.results or [], key=lambda r: r["rank"])]
    return GoogleTop(phrase=phrase, captured_on=newest, depth=row.depth, features=list(row.features or []), results=out[:TOP_SHOWN],
                     mine=next((r for r in out if r.mine), None))
