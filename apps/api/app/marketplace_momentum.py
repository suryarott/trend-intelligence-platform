"""Marketplace momentum of one catalogue product: how its Amazon listing moved on the charts and in keyword search lately.

The product scraper computes these signals daily (its backend/signals.py) and apps/ingestion-engine app/connectors/scrape_feed.py stages
each one; they reach raw_signals with their numbers kept in `metrics` (metric, value, window, inputs, entity_id). Until now only their
one-line text was read, for trend clustering. This module reads the numbers back for one product.

- A product is matched by its ASIN (rank_tracking.asin_of: its external id or SKU). Amazon chart signals carry the ASIN as entity_id;
  keyword search signals carry `<site>:<ASIN>` (the scraper's adapters/search.py), the site being this server's Amazon without `www.`.
- Read: rank_climb (places gained since the listing's previous reading; on the charts a fall is negative), new_on_chart (entered a chart,
  or held a new top-10 place in search; the value is the rank) and review_velocity (new reviews a day). Newest reading per listing.
- factor(): -1..+1 for opportunity scoring. A new entry counts +1, a climb or fall of CLIMB_SCALE places or more counts +-1, smaller moves
  proportionally; averaged over the product's listings. No signal is 0: no data is not a falling product. The scraper publishes no scores
  until its backtest shows a metric predicts 28 days out, so scoring uses this only under a rule version that sets
  marketplace_momentum_weight (app/tasks/opportunity.py).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from pydantic import BaseModel
from sqlalchemy import literal_column, select, text

from app.models import RawSignal
from app.pricing_markets import HOME
from app.rank_tracking import asin_of

WINDOW_DAYS = 14  # two weekly chart readings; the scraper's search "new" is two weeks too
CLIMB_SCALE = 10  # places counted as a full move: the scraper's MIN_CLIMB for search
RANK_METRICS = ("rank_climb", "new_on_chart")
METRICS = (*RANK_METRICS, "review_velocity")
# Both written literally, never with bind parameters, so Postgres can use the partial index ix_raw_signals_signal_entity (migration 0103).
SIGNAL_ROWS = text("raw_signals.external_id LIKE 'signal:%'")
ENTITY_ID = literal_column("raw_signals.metrics->>'entity_id'")
AMAZON_SITE = HOME.amazon_domain.removeprefix("www.")


class Movement(BaseModel):
    metric: str  # rank_climb | new_on_chart | review_velocity
    value: float  # places gained | rank now | reviews a day
    rank: int | None  # the listing's rank at the newest reading
    day: date  # the newest reading's day
    source: str  # scrape_amazon_charts | scrape_search
    listing: str  # the chart or search phrase, without the market prefix
    url: str | None


class MarketplaceMomentum(BaseModel):
    asin: str | None  # None: the product has no ASIN, so nothing can be matched
    window_days: int
    movements: list[Movement]  # newest per listing and metric, newest first
    factor: float  # -1..+1, see the module note


def signal_keys(asin: str) -> list[str]:
    """The entity ids the scraper gives this ASIN: on the Amazon charts, and in this market's Amazon keyword search."""
    return [asin, f"{AMAZON_SITE}:{asin}"]


def to_movement(signal: RawSignal) -> Movement:
    """One staged scraper signal as a Movement. A signal without its documented metrics is a feed fault: KeyError, not a guess."""
    m = signal.metrics
    return Movement(
        metric=m["metric"], value=float(m["value"]), rank=m["inputs"][-1].get("rank"), day=date.fromisoformat(m["window"]["to"]),
        source=signal.source, listing=(signal.query or "").split(":", 1)[-1], url=signal.url,
    )


def newest_per_listing(movements: list[Movement]) -> list[Movement]:
    """The newest movement of each (source, listing, metric), newest first."""
    newest: dict[tuple[str, str, str], Movement] = {}
    for mv in sorted(movements, key=lambda mv: mv.day):
        newest[(mv.source, mv.listing, mv.metric)] = mv
    return sorted(newest.values(), key=lambda mv: (-mv.day.toordinal(), mv.source, mv.listing, mv.metric))


def rank_score(movement: Movement) -> float:
    """-1..+1 for one rank movement: a new entry is +1, a climb or fall is scaled by CLIMB_SCALE."""
    if movement.metric == "new_on_chart":
        return 1.0
    return max(-1.0, min(1.0, movement.value / CLIMB_SCALE))


def factor(movements: list[Movement]) -> float:
    """The mean rank score of the newest rank movement of each listing; 0.0 with none."""
    newest: dict[tuple[str, str], Movement] = {}
    for mv in sorted((mv for mv in movements if mv.metric in RANK_METRICS), key=lambda mv: mv.day):
        newest[(mv.source, mv.listing)] = mv
    if not newest:
        return 0.0
    return sum(rank_score(mv) for mv in newest.values()) / len(newest)


async def read_signals(db, asin: str, since: date) -> list[RawSignal]:
    """The scraper's momentum signals for this ASIN observed on or after `since` (raw_signals is platform-wide: no RLS)."""
    rows = await db.execute(
        select(RawSignal).where(
            SIGNAL_ROWS,
            ENTITY_ID.in_(signal_keys(asin)),
            RawSignal.metrics["metric"].astext.in_(METRICS),
            RawSignal.observed_at >= datetime.combine(since, time.min, tzinfo=timezone.utc),
        )
    )
    return list(rows.scalars())


async def product_momentum(db, product, today: date | None = None) -> MarketplaceMomentum:
    """The product's marketplace momentum over the last WINDOW_DAYS."""
    asin = asin_of(product)
    if asin is None:
        return MarketplaceMomentum(asin=None, window_days=WINDOW_DAYS, movements=[], factor=0.0)
    since = (today or date.today()) - timedelta(days=WINDOW_DAYS)
    movements = [mv for mv in map(to_movement, await read_signals(db, asin, since)) if mv.day >= since]
    newest = newest_per_listing(movements)
    return MarketplaceMomentum(asin=asin, window_days=WINDOW_DAYS, movements=newest, factor=factor(newest))
