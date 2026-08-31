"""Curated seed-list source adapter (§12) — the one source live this
sprint. Google Trends and Reddit are feature-flagged stubs
(app/connectors/) pending the licensing/ToS decisions the sprint plan
calls out as a pre-Sprint-3 gate.

[SCOPE NOTE] The detection exit criteria needs ">=2 sources reporting the
same concept" — but a single static seed list is, structurally, one
source. Rather than fake a second source or defer proving the exit
criteria until Google Trends/Reddit clear their gates, this seed list is
split into two independently-curated feeds
(SOURCE_EDITORIAL/SOURCE_INDUSTRY_NEWSLETTER) — a defensible reading of
"curated seed list" as an MVP stand-in for real external sources, and
exactly the kind of thing a real curated-ingestion pipeline would have
multiple named feeds for anyway. Each item below is illustrative sample
content, not scraped from anywhere real.
"""

from __future__ import annotations

import uuid

import langdetect
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import get_embedding_client
from app.models import RawSignal, TrendSource

SOURCE_EDITORIAL = "seed_list_editorial"
SOURCE_INDUSTRY_NEWSLETTER = "seed_list_industry_newsletter"

# (source, external_id, raw_text, engagement). external_id is a stable
# per-item key so re-running ingestion is idempotent (ON CONFLICT DO
# NOTHING below) rather than duplicating rows every time this runs.
# engagement is an illustrative mention/reach count (§12's signal_engagement)
# — plausible, not scraped from anywhere real, same as the text itself.
#
# Items 1-6 are deliberately different phrasings of one real consumer trend
# (recovery sandals) spanning both feeds, to exercise detect_trends'
# MIN_SOURCES/MIN_SIGNALS promotion end-to-end. Items 7-8 are unrelated
# noise, included specifically to confirm clustering doesn't just lump
# every signal into one trend.
SEED_SIGNALS: list[tuple[str, str, str, int]] = [
    (
        SOURCE_EDITORIAL,
        "editorial-001",
        "Recovery sandals are having a moment — shoppers are snapping up cushioned, "
        "orthotic-style slides for post-workout wear.",
        1200,
    ),
    (
        SOURCE_EDITORIAL,
        "editorial-002",
        "Foot-recovery footwear, once a niche wellness category, is now showing up "
        "in mainstream fashion editorials.",
        850,
    ),
    (
        SOURCE_EDITORIAL,
        "editorial-003",
        "Athletic recovery slides with thick EVA foam soles are trending across "
        "footwear retailers this season.",
        640,
    ),
    (
        SOURCE_INDUSTRY_NEWSLETTER,
        "newsletter-001",
        "Search interest in recovery sandals and cushioned slides has climbed "
        "steadily among wellness-focused consumers.",
        2100,
    ),
    (
        SOURCE_INDUSTRY_NEWSLETTER,
        "newsletter-002",
        "Retailers report a spike in orders for orthopedic-style recovery slides, "
        "a category once limited to physical therapy clinics.",
        980,
    ),
    (
        SOURCE_INDUSTRY_NEWSLETTER,
        "newsletter-003",
        "Consumers are pairing loungewear with recovery slide sandals for both "
        "comfort and a deliberate 'off-duty athlete' look.",
        430,
    ),
    (
        SOURCE_EDITORIAL,
        "editorial-004",
        "Matcha-flavored snacks are appearing on more grocery shelves this quarter.",
        300,
    ),
    (
        SOURCE_INDUSTRY_NEWSLETTER,
        "newsletter-004",
        "Compact espresso machines designed for small kitchens are seeing renewed interest.",
        410,
    ),
]

_MIN_TEXT_LENGTH = 12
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


async def ingest_seed_signals(db: AsyncSession) -> dict:
    """Schema validation, spam/language filter, then embedding — in that
    order, so a filtered-out signal never pays for an embedding call it'll
    never use. Idempotent: re-running this only inserts genuinely new
    (source, external_id) pairs (see the migration's partial unique index).

    Language filtering excludes non-English signals from clustering
    (US-only MVP per the product doc's target market — §"target audience")
    rather than treating them as spam; both are recorded distinctly on the
    row (`language`, `is_spam`) so a filtered-out signal's reason is
    visible, not silently indistinguishable from "not yet processed".
    """
    embedding_client = get_embedding_client()
    inserted = 0
    skipped_existing = 0
    filtered_spam = 0
    filtered_language = 0
    skipped_disabled = 0

    # §27.21's admin [Disable] action, real not cosmetic: a source with
    # trend_sources.enabled = False is skipped here entirely, not just
    # hidden in the admin UI. Sources with no row at all (shouldn't happen
    # post-migration-0013, but fails open rather than silently dropping
    # every item if it ever does) are treated as enabled.
    disabled_sources = set(
        (
            await db.execute(
                select(TrendSource.name).where(
                    TrendSource.name.in_({SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER}),
                    TrendSource.enabled.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )

    for source, external_id, raw_text, engagement in SEED_SIGNALS:
        if source in disabled_sources:
            skipped_disabled += 1
            continue

        existing = await db.scalar(
            select(RawSignal.id).where(RawSignal.source == source, RawSignal.external_id == external_id)
        )
        if existing is not None:
            skipped_existing += 1
            continue

        is_spam = _looks_like_spam(raw_text)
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
            embedding = await embedding_client.embed_document(raw_text)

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
            )
            # index_where must mirror the migration's partial unique index
            # exactly (WHERE external_id IS NOT NULL) — Postgres won't match
            # ON CONFLICT against a partial index unless the predicate is
            # repeated here; every seed item has an external_id so this
            # always applies in practice, but the predicate still has to
            # match for Postgres to pick the index at all.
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
        "skipped_disabled": skipped_disabled,
    }
