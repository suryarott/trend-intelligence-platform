"""Shared ingestion mechanics (§12) — schema validation, spam/language
filtering, idempotent insert, embedding. Every signal funnels through `ingest_raw_signals()` so a signal
from any source gets exactly the same treatment; only *fetching* the raw
items differs per source.

Split out of app/ingestion/seed_list.py when Google Trends and Reddit
went from stubs to real connectors — before that, this logic only had
one caller and didn't need to be its own module.
"""

from __future__ import annotations

import asyncio
import uuid

import langdetect
from langdetect import DetectorFactory
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import get_embedding_client, get_llm_client
from app.ingestion.sources import SOURCE_DATAFORSEO_KEYWORDS
from app.models import RawSignal, Trend, TrendSource
from app.query_relevance import is_unrelated, parse_rising_query
from app.signal_text import topic_text

# langdetect samples at random unless seeded, so a borderline post could be English on one run and dropped on the next
# (PR #109: one sentence came back Afrikaans on 39 of 50 calls). Seeded, the same text always gets the same answer.
DetectorFactory.seed = 0

_MIN_TEXT_LENGTH = 12
_JUDGE_CONCURRENCY = 4  # model calls in flight at once, as in the catalog import
_MIN_ALPHA_RATIO = 0.4


def _looks_like_spam(text: str) -> bool:
    """Heuristic only — length + alphabetic-character ratio, not a trained
    classifier. Real enough to reject garbage (empty/near-empty text,
    punctuation/emoji noise) without pretending to be more than it is;
    swap for something trained once there's a labeled dataset to train it on.
    """
    stripped = text.strip()
    if len(stripped) < _MIN_TEXT_LENGTH:
        return True
    letters = sum(c.isalpha() for c in stripped)
    return (letters / len(stripped)) < _MIN_ALPHA_RATIO


async def looks_unrelated(text: str) -> bool:
    """A "rising search" signal whose query is not about its product (see app/query_relevance.py). The model
    is only asked for the few that need it; with no model configured the rule alone decides."""
    if parse_rising_query(text) is None:
        return False
    try:
        llm = get_llm_client()
    except Exception:  # noqa: BLE001 — no model configured (tests, a fresh environment)
        llm = None
    return await is_unrelated(text, llm)


async def is_source_enabled(db: AsyncSession, source_name: str) -> bool:
    """§27.21's admin [Disable] action, real not cosmetic. A source with no
    trend_sources row at all (shouldn't happen post-migration-0013, but
    fails open rather than silently dropping every item if it ever does)
    is treated as enabled."""
    row = await db.scalar(select(TrendSource.enabled).where(TrendSource.name == source_name))
    return True if row is None else row


# Migration 0037's optional evidence columns — passed through verbatim when
# a caller supplies them (see ingest_raw_signals' `items` shape).
EVIDENCE_FIELDS = (
    "url", "published_at", "query", "metrics", "collector", "collector_run_id", "query_set_version", "observed_at",
)


async def _judge_unrelated(db: AsyncSession, items: list[tuple]) -> dict[int, bool]:
    """{index: is it unrelated} for the NEW rising-search items. Each needs one model call, which made a batch of a few hundred
    take over ten minutes one at a time; a few at a time is several times faster. Items that already exist, that are spam
    by the cheap rule or that are not rising searches are not asked about (the same calls as before, only concurrent)."""
    new: list[int] = []
    for i, item in enumerate(items):
        source, external_id, raw_text = item[:3]
        if _looks_like_spam(raw_text) or parse_rising_query(raw_text) is None:
            continue
        if await db.scalar(select(RawSignal.id).where(RawSignal.source == source, RawSignal.external_id == external_id)) is None:
            new.append(i)
    gate = asyncio.Semaphore(_JUDGE_CONCURRENCY)

    async def judge(i: int) -> tuple[int, bool]:
        async with gate:
            return i, await looks_unrelated(items[i][2])

    return dict(await asyncio.gather(*(judge(i) for i in new)))


async def _refresh_volume(db: AsyncSession, signal: RawSignal, raw_text: str, engagement: int | None, observed_at) -> None:
    """A phrase's newer monthly search volume replaces the old one, and its trend's total moves by the difference. The embedding
    stays (it is of the phrase alone, app/signal_text.py) and so does ingested_at: a new figure is not a new mention."""
    change = (engagement or 0) - (signal.engagement or 0)
    if signal.trend_id is not None and change:
        await db.execute(update(Trend).where(Trend.id == signal.trend_id).values(
            total_engagement=func.greatest(Trend.total_engagement + change, 0)))
    signal.raw_text, signal.engagement, signal.observed_at = raw_text, engagement, observed_at or signal.observed_at


async def ingest_raw_signals(db: AsyncSession, items: list[tuple]) -> dict:
    """Schema validation, spam/language filter, then embedding — in that
    order, so a filtered-out signal never pays for an embedding call it'll
    never use. Idempotent: re-running this only inserts genuinely new
    (source, external_id) pairs (see migration 0006's partial unique index).

    `items` is (source, external_id, raw_text, engagement), optionally
    with a 5th element: a dict of EVIDENCE_FIELDS (migration 0037) —
    staged_ingestion passes the ingestion engine's URL/publish time/
    metrics/provenance through this way. Does NOT check trend_sources.enabled itself (callers do that per
    source before building `items`, since "is this source enabled" is a
    per-source question, not a per-item one — see is_source_enabled()
    above and each source's own ingest_*() wrapper).

    Language filtering excludes non-English signals from clustering
    (US-only MVP per the product doc's target market) rather than treating
    them as spam; both are recorded distinctly on the row (`language`,
    `is_spam`) so a filtered-out signal's reason is visible, not silently
    indistinguishable from "not yet processed".
    """
    embedding_client = get_embedding_client()
    inserted = 0
    skipped_existing = 0
    filtered_spam = 0
    filtered_language = 0
    unrelated = await _judge_unrelated(db, items)

    for index, item in enumerate(items):
        source, external_id, raw_text, engagement = item[:4]
        evidence = {k: v for k, v in (item[4] if len(item) > 4 else {}).items() if k in EVIDENCE_FIELDS}
        existing = await db.scalar(
            select(RawSignal).where(RawSignal.source == source, RawSignal.external_id == external_id)
        )
        if existing is not None:
            if source == SOURCE_DATAFORSEO_KEYWORDS:
                await _refresh_volume(db, existing, raw_text, engagement, evidence.get("observed_at"))
            skipped_existing += 1
            continue

        is_spam = _looks_like_spam(raw_text) or unrelated.get(index, False)
        try:
            language = langdetect.detect(raw_text) if not is_spam else None
        except langdetect.LangDetectException:
            # Text too short/ambiguous for langdetect to call — treat like
            # any other filtered-out signal rather than raising: the source
            # data itself isn't malformed, just not embeddable.
            language = None

        embedding = None
        if is_spam:
            filtered_spam += 1
        elif language != "en":
            filtered_language += 1
        else:
            embedding = await embedding_client.embed_document(topic_text(raw_text))

        stmt = (
            pg_insert(RawSignal)
            .values(
                id=uuid.uuid4(),
                source=source,
                external_id=external_id,
                raw_text=raw_text,
                language=language,
                is_spam=is_spam,
                embedding=embedding,
                engagement=engagement,
                **evidence,
            )
            # index_where must mirror the migration's partial unique index
            # exactly (WHERE external_id IS NOT NULL) — Postgres won't match
            # ON CONFLICT against a partial index unless the predicate is
            # repeated here.
            .on_conflict_do_nothing(
                index_elements=["source", "external_id"],
                index_where=RawSignal.external_id.is_not(None),
            )
        )
        await db.execute(stmt)
        inserted += 1

    await db.commit()
    return {
        "inserted": inserted,
        "skipped_existing": skipped_existing,
        "filtered_spam": filtered_spam,
        "filtered_language": filtered_language,
    }
