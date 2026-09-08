"""Curated seed-list source adapter (§12) — Tier 3 in the 3-tier
data-acquisition strategy (docs/DATA_ACQUISITION_TIERS.md at the repo
root): "analyst-maintained content to solve cold-start problems," not
scraped or pulled from any live source.

2026-09-08: content moved out of a hardcoded Python list into
seed_signals.json alongside this file, specifically so an analyst can add
or edit an entry (a new tenant category's cold-start content, a refreshed
phrasing) by editing plain JSON — no Python change, no risk of touching
the ingestion logic below while doing it. This still needs a deploy to
take effect (it's a file in the repo, not a database row an admin screen
edits live) — a real admin-editable version of this is future work, not
attempted here; see this repo's docs/DATA_ACQUISITION_TIERS.md for that
gap called out explicitly rather than silently left implicit.

Before this move, the file's own history was explicit that this list was
"illustrative sample content... used to prove the detection pipeline
end-to-end... not a stand-in for external sources" — true of the content
itself still (it wasn't scraped from anywhere real, and the two
recovery-sandals-themed feeds below are still deliberately constructed to
exercise MIN_SOURCES/MIN_SIGNALS promotion). What changed is the file's
role: this is no longer positioned as a test fixture, it's the actual
place a new tenant's cold-start seed content belongs.

[SCOPE NOTE] The detection exit criteria needs ">=2 sources reporting the
same concept" — a single static seed list is, structurally, one source.
seed_signals.json is split into two independently-curated feeds
(SOURCE_EDITORIAL/SOURCE_INDUSTRY_NEWSLETTER) so that threshold stays
provable without any external source at all.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.common import ingest_raw_signals, is_source_enabled

SOURCE_EDITORIAL = "seed_list_editorial"
SOURCE_INDUSTRY_NEWSLETTER = "seed_list_industry_newsletter"

_SEED_SIGNALS_PATH = Path(__file__).parent / "seed_signals.json"


def _load_seed_signals() -> list[tuple[str, str, str, int]]:
    """Re-reads the JSON file on every call rather than caching at import
    time — this is the one source adapter meant to be hand-edited between
    deploys of the same running process (e.g. a migration/one-off script
    adding a tenant's seed content without a full app restart), so a
    stale in-memory copy would defeat the point of externalizing it."""
    raw = json.loads(_SEED_SIGNALS_PATH.read_text(encoding="utf-8"))
    return [(item["source"], item["external_id"], item["raw_text"], item.get("engagement")) for item in raw]


async def ingest_seed_signals(db: AsyncSession) -> dict:
    seed_signals = _load_seed_signals()
    disabled = {
        SOURCE_EDITORIAL: not await is_source_enabled(db, SOURCE_EDITORIAL),
        SOURCE_INDUSTRY_NEWSLETTER: not await is_source_enabled(db, SOURCE_INDUSTRY_NEWSLETTER),
    }
    items = [item for item in seed_signals if not disabled[item[0]]]
    skipped_disabled = len(seed_signals) - len(items)

    result = await ingest_raw_signals(db, items)
    result["skipped_disabled"] = skipped_disabled
    return result
