"""Curated seed-list source adapter (§12). Illustrative, hand-written
content — never scraped or pulled from a real API — used to prove the
detection pipeline end-to-end (">=2 sources reporting the same concept")
before Google Trends/Reddit existed as real sources. Now that both are
real (see app/ingestion/google_trends.py, app/ingestion/reddit.py), this
stays in place as a reliable, zero-dependency cold-start source — see
§36/§41 on curated seed content's role there — not as a stand-in for
external sources anymore.

[SCOPE NOTE] The detection exit criteria needs ">=2 sources reporting the
same concept" — a single static seed list is, structurally, one source.
This seed list is split into two independently-curated feeds
(SOURCE_EDITORIAL/SOURCE_INDUSTRY_NEWSLETTER) so that threshold is
provable without any external source at all. Each item below is
illustrative sample content, not scraped from anywhere real.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.common import ingest_raw_signals, is_source_enabled

SOURCE_EDITORIAL = "seed_list_editorial"
SOURCE_INDUSTRY_NEWSLETTER = "seed_list_industry_newsletter"

# (source, external_id, raw_text, engagement). external_id is a stable
# per-item key so re-running ingestion is idempotent (ON CONFLICT DO
# NOTHING in app/ingestion/common.py) rather than duplicating rows every
# time this runs. engagement is an illustrative mention/reach count
# (§12's signal_engagement) — plausible, not scraped from anywhere real,
# same as the text itself.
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


async def ingest_seed_signals(db: AsyncSession) -> dict:
    disabled = {
        SOURCE_EDITORIAL: not await is_source_enabled(db, SOURCE_EDITORIAL),
        SOURCE_INDUSTRY_NEWSLETTER: not await is_source_enabled(db, SOURCE_INDUSTRY_NEWSLETTER),
    }
    items = [item for item in SEED_SIGNALS if not disabled[item[0]]]
    skipped_disabled = len(SEED_SIGNALS) - len(items)

    result = await ingest_raw_signals(db, items)
    result["skipped_disabled"] = skipped_disabled
    return result
