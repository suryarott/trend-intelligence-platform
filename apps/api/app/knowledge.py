"""The knowledge index Ask searches (docs/RAG_PLAN.md, phase 1): one card per trend, recent news article, best-seller list and
client product, stored in knowledge_chunks (migration 0118) with a vector and full-text index.

A card is plain text built from facts the platform already holds; nothing here calls a model except the local embedder.
`stable_text` is what the vector is built from: the words that say what the card is about, without the counts that move every
day, so a card is embedded again only when its subject changes. `body` is the full text Ask shows and cites, rewritten in place
whenever a fact changes.

Each market has its own database; best-seller lists are still filtered to the server's own market (settings.market), because the
listing table records a country on every row.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.bestsellers import CHART_INDUSTRIES
from app.llm import EmbeddingClient
from app.models import KnowledgeChunk, NewsArticle, Product, RawSignal, Trend, TrendMetric
from app.signal_text import topic_text

NEWS_DAYS = 60  # older articles leave the index
HIDDEN_TREND_STATUSES = ("merged", "retired")  # what the Trends pages never show
SAMPLE_SIGNALS = 3  # example posts/searches on a trend card, most engaged first
TREND_SOURCES = 5
SIGNAL_CHARS = 160
BESTSELLER_ITEMS = 20  # the top of each list
LISTING_CHARS = 90
PRODUCT_DESCRIPTION_CHARS = 600


@dataclass(frozen=True)
class Card:
    source_type: str  # trend | news | bestseller | product (ck_knowledge_chunks_source_type)
    source_id: str
    title: str
    body: str
    url: str | None = None
    published_at: datetime | None = None
    stable_text: str | None = None  # what the vector is built from; title and body when None

    @property
    def key(self) -> tuple[str, str]:
        return self.source_type, self.source_id

    @property
    def embed_text(self) -> str:
        return self.stable_text if self.stable_text is not None else f"{self.title}\n{self.body}"

    @property
    def embed_hash(self) -> str:
        return hashlib.sha256(self.embed_text.encode()).hexdigest()


def _labels(values: list[str] | None) -> str:
    return ", ".join(values or []) or "none"


def trend_card(trend, metric, samples: list[str], sources: list[str]) -> Card:
    """A trend as its page shows it: stage, category, type, reach, its latest day and a few example signals."""
    about = [f"Category: {_labels(trend.category)}", f"Type: {_labels(trend.trend_type)}"]
    lines = [f"Stage: {trend.lifecycle_stage or 'unknown'}", *about,
             f"Seen in {trend.signal_count} signals from {trend.source_count} sources: {', '.join(sources) or 'none'}"]
    if trend.price_band:
        lines.append(f"Price band: {trend.price_band}")
    if metric is not None:
        velocity = "n/a" if metric.velocity is None else f"{metric.velocity:.2f}"
        lines.append(f"Latest day {metric.period_date:%Y-%m-%d}: {metric.signal_volume} signals, velocity {velocity}")
    lines += [f"Example: {sample}" for sample in samples]
    return Card("trend", str(trend.id), trend.name, "\n".join(lines), url=f"/trends/{trend.id}",
                stable_text="\n".join([trend.name, *about, *samples]))


def news_card(article) -> Card:
    summary = (article.summary or "").strip()
    lines = [summary] if summary else []
    lines.append(f"Source: {article.source}, published {article.published_at:%Y-%m-%d}")
    if article.categories:
        lines.append(f"Categories: {_labels(article.categories)}")
    return Card("news", str(article.id), article.title, "\n".join(lines), url=article.url, published_at=article.published_at,
                stable_text=f"{article.title}\n{summary}")


def bestseller_card(marketplace: str, chart: str, label: str, day, items: list) -> Card:
    """One best-seller list on its latest day. The vector is built from the list's name and its products in name order, so a
    reshuffle of ranks or prices rewrites the text without embedding it again."""
    title = f"{marketplace.title()} best sellers: {label}"
    lines = [f"List of {day:%Y-%m-%d}, top {len(items)}:"]
    for item in items:
        line = f"{item.rank}. {item.title[:LISTING_CHARS]}, {item.currency} {item.price}"
        if item.rating is not None:
            line += f", rated {item.rating}" + (f" ({item.rating_count} ratings)" if item.rating_count else "")
        lines.append(line)
    names = sorted(item.title[:LISTING_CHARS] for item in items)
    return Card("bestseller", f"{marketplace}:{chart}", title, "\n".join(lines), stable_text="\n".join([title, *names]))


def product_card(product) -> Card:
    lines = [f"Category: {product.category or 'none'}", f"Tags: {_labels(product.tags)}"]
    if product.price is not None:
        lines.append(f"Price: {product.price}")
    if product.description:
        lines.append(product.description[:PRODUCT_DESCRIPTION_CHARS])
    return Card("product", str(product.id), product.name, "\n".join(lines), url=f"/products/{product.id}")


async def trend_cards(db: AsyncSession) -> list[Card]:
    trends = (await db.execute(select(Trend).where(Trend.status.notin_(HIDDEN_TREND_STATUSES)))).scalars().all()
    ids = [t.id for t in trends]
    if not ids:
        return []
    metrics = {m.trend_id: m for m in (await db.execute(
        select(TrendMetric).distinct(TrendMetric.trend_id).where(TrendMetric.trend_id.in_(ids))
        .order_by(TrendMetric.trend_id, TrendMetric.period_date.desc()))).scalars()}
    ranked = select(RawSignal.trend_id, RawSignal.raw_text, func.row_number().over(
        partition_by=RawSignal.trend_id, order_by=(RawSignal.engagement.desc().nulls_last(), RawSignal.id)).label("n")
    ).where(RawSignal.trend_id.in_(ids), RawSignal.is_spam.is_(False)).subquery()
    samples: dict = {}
    for trend_id, raw_text in (await db.execute(
            select(ranked.c.trend_id, ranked.c.raw_text).where(ranked.c.n <= SAMPLE_SIGNALS).order_by(ranked.c.trend_id, ranked.c.n))).all():
        samples.setdefault(trend_id, []).append(topic_text(raw_text)[:SIGNAL_CHARS])
    sources: dict = {}
    for trend_id, source, _ in (await db.execute(
            select(RawSignal.trend_id, RawSignal.source, func.count()).where(RawSignal.trend_id.in_(ids), RawSignal.is_spam.is_(False))
            .group_by(RawSignal.trend_id, RawSignal.source).order_by(RawSignal.trend_id, func.count().desc(), RawSignal.source))).all():
        sources.setdefault(trend_id, []).append(source)
    return [trend_card(t, metrics.get(t.id), samples.get(t.id, []), sources.get(t.id, [])[:TREND_SOURCES]) for t in trends]


async def news_cards(db: AsyncSession) -> list[Card]:
    since = datetime.now(timezone.utc) - timedelta(days=NEWS_DAYS)
    return [news_card(a) for a in (await db.execute(select(NewsArticle).where(NewsArticle.published_at >= since))).scalars()]


_LATEST_BESTSELLERS = text(
    """
    WITH latest AS (
        SELECT marketplace, query, max(captured_on) AS day FROM marketplace_listing_snapshots
        WHERE page_type = 'bestseller' AND country = :country GROUP BY marketplace, query
    )
    SELECT DISTINCT ON (s.marketplace, s.query, s.rank)
           s.marketplace, s.query, s.captured_on, s.rank, s.title, s.price, s.currency, s.rating, s.rating_count
    FROM marketplace_listing_snapshots s
    JOIN latest l ON l.marketplace = s.marketplace AND l.query = s.query AND l.day = s.captured_on
    WHERE s.page_type = 'bestseller' AND s.country = :country AND s.rank <= :top
    ORDER BY s.marketplace, s.query, s.rank, s.captured_at DESC
    """
)


async def bestseller_cards(db: AsyncSession, country: str) -> list[Card]:
    """Every best-seller list of `country` (Amazon's charts and other sites' lists) on its latest day."""
    lists: dict[tuple[str, str], list] = {}
    for row in (await db.execute(_LATEST_BESTSELLERS, {"country": country, "top": BESTSELLER_ITEMS})).all():
        lists.setdefault((row.marketplace, row.query), []).append(row)
    labels = CHART_INDUSTRIES.get(country, {})
    return [bestseller_card(marketplace, chart, labels.get(chart, chart), items[0].captured_on, items)
            for (marketplace, chart), items in lists.items()]


async def product_cards(db: AsyncSession, organization_id: uuid.UUID) -> list[Card]:
    """The organisation's live catalogue (not its watch-list ideas). Run with the organisation set as tenant (RLS)."""
    products = await db.execute(select(Product).where(Product.organization_id == organization_id, Product.status == "active"))
    return [product_card(p) for p in products.scalars()]


async def sync_cards(db: AsyncSession, embedder: EmbeddingClient, cards: list[Card],
                     organization_id: uuid.UUID | None = None) -> dict[str, int]:
    """Makes the owner's stored cards (market-wide when organization_id is None) exactly `cards`: embeds a new card or one whose
    stable text changed, rewrites one whose shown text changed, and deletes a card whose source is gone. Does not commit."""
    owner = KnowledgeChunk.organization_id.is_(None) if organization_id is None else KnowledgeChunk.organization_id == organization_id
    stored = {(r.source_type, r.source_id): r for r in (await db.execute(
        select(KnowledgeChunk.source_type, KnowledgeChunk.source_id, KnowledgeChunk.embed_hash, KnowledgeChunk.title,
               KnowledgeChunk.body, KnowledgeChunk.url, KnowledgeChunk.published_at).where(owner))).all()}
    wanted = {card.key: card for card in cards}
    counts = {"embedded": 0, "rewritten": 0, "unchanged": 0, "removed": 0}
    for key, card in wanted.items():
        shown = {"title": card.title, "body": card.body, "url": card.url, "published_at": card.published_at}
        row = stored.get(key)
        if row is None or row.embed_hash != card.embed_hash:
            changes = {**shown, "embed_hash": card.embed_hash, "embedding": await embedder.embed_document(card.embed_text),
                       "organization_id": organization_id, "updated_at": func.now()}
            await db.execute(insert(KnowledgeChunk).values(source_type=card.source_type, source_id=card.source_id, **changes)
                             .on_conflict_do_update(constraint="uq_knowledge_chunks_source", set_=changes))
            counts["embedded"] += 1
        elif (row.title, row.body, row.url, row.published_at) != tuple(shown.values()):
            await db.execute(update(KnowledgeChunk).where(owner, KnowledgeChunk.source_type == card.source_type,
                                                          KnowledgeChunk.source_id == card.source_id).values(**shown, updated_at=func.now()))
            counts["rewritten"] += 1
        else:
            counts["unchanged"] += 1
    gone = [key for key in stored if key not in wanted]
    if gone:
        await db.execute(delete(KnowledgeChunk).where(owner, tuple_(KnowledgeChunk.source_type, KnowledgeChunk.source_id).in_(gone)))
        counts["removed"] = len(gone)
    return counts
