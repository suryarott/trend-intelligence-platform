"""Apify social source rows — the eight platforms added alongside
apps/ingestion-engine's apify_social.py (which also absorbed 0033's
apify_reddit connector; that row is unchanged).

Revision ID: 0034_apify_social_sources
Revises: 0033_apify_reddit_source
Create Date: 2026-09-26

Same shape as 0033: status='STUB'/enabled=false until the operator's own
Apify token turns the engine side on AND an admin enables each source in
Source Mgmt (app/tasks/staged_ingestion.py only consumes enabled
sources). Every legal_basis says plainly what this is — Tier 2
vendor-mediated scraping, the category amazon/tiktok were removed over on
2026-09-09 — rather than dressing it up.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0034_apify_social_sources"
down_revision: Union[str, None] = "0033_apify_reddit_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COMMON = (
    "Tier 2 vendor-mediated scraping: an Apify Store Actor reads the platform's public, logged-out "
    "pages on our behalf and resells the result — the same risk category this codebase removed "
    "amazon/tiktok (omkarcloud) over on 2026-09-09, chosen deliberately by the user after that "
    "precedent was explained. No login or cookies used. Pay-per-result. Ships disabled: requires "
    "APIFY_CONNECTOR_ENABLED=true plus APIFY_API_TOKEN in apps/ingestion-engine/.env."
)

SOURCES = {
    "apify_instagram": "Instagram hashtag posts via apify/instagram-hashtag-scraper. ",
    "apify_tiktok": "TikTok keyword search via clockworks/tiktok-scraper. ",
    "apify_x": "X keyword search via apidojo/tweet-scraper (50-tweet minimum per run). ",
    "apify_facebook": (
        "Facebook public page posts via apify/facebook-posts-scraper. Page-URL only — no keyword "
        "search logged-out, so this is brand-page monitoring, not open trend discovery. "
    ),
    "apify_youtube": (
        "YouTube keyword search via streamers/youtube-scraper — additive to the official Tier 1 "
        "youtube source (Data API mostPopular chart), which is preferable wherever it suffices. "
    ),
    "apify_pinterest": (
        "Pinterest keyword search via bovi/pinterest-scraper — every pay-per-result Pinterest Actor "
        "was thinly used when chosen; swap if it proves unreliable. "
    ),
    "apify_threads": "Threads keyword search via themineworks/threads-scraper (one query per run). ",
    "apify_snapchat": (
        "Snapchat public Spotlight videos via maximedupre/snapchat-user-spotlight-scraper. Username "
        "only — no keyword search exists logged-out, and it ships with no seed usernames. "
    ),
}


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO trend_sources (name, category, status, enabled, legal_basis) "
            "VALUES (:name, 'social', 'STUB', false, :legal_basis) ON CONFLICT (name) DO NOTHING"
        ),
        [{"name": name, "legal_basis": detail + _COMMON} for name, detail in SOURCES.items()],
    )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM trend_sources WHERE name = ANY(:names)"), {"names": list(SOURCES)})
