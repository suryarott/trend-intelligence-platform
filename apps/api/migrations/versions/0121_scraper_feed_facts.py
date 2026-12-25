"""What the product scraper already sends and the platform did not keep: AliExpress and Alibaba supplier facts, Meta's top ads and public
social accounts.

Revision ID: 0121_scraper_feed_facts
Revises: 0120_ask_feedback
Create Date: 2026-12-25

  marketplace_listing_snapshots.facts  the supplier facts of an AliExpress or Alibaba search result (feed v9): minimum order, units sold,
                                       supplier years and level, reorder rate, ...; null for every other site
  meta_top_ads                         the first active ads Meta's Ad Library shows for a keyword (feed v8 `ad` records): advertiser, start
                                       day, platforms. Never the ad's text or media, as in meta_ad_snapshots (0104). app/meta_ads.py names
                                       the brands from them for a phrase the paid search has not read
  social_account_snapshots             each tracked public account's day: followers, likes, posts (feed v10 `social_profiles`)
  social_post_snapshots                a YouTube channel's latest videos and their views, per day

Market data shared by every client: no organisation id, no row-level security.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "0121_scraper_feed_facts"
down_revision: Union[str, None] = "0120_ask_feedback"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOCIAL_BASIS = ("Our scraper: the public, logged-out profile pages of the YouTube channels and TikTok accounts the team adds, one read per "
                "account a day; robots.txt allows both (2026-12-06), both sites'' terms forbid automated access and the owner accepts that risk.")
META_BASIS = ("Our scraper: the count of active ads Meta''s public Ad Library shows for a keyword, logged out (library facebook-gql-scraper), "
              "the day''s top 25 keywords per market, and for the first 10 of them the top ads'' advertiser, start day and platforms. "
              "No ad text, media or personal data.")
META_BASIS_BEFORE = ("Our scraper: the count of active ads Meta''s public Ad Library shows for a keyword, logged out (library facebook-gql-scraper), "
                     "the day''s top 25 keywords per market. Only the count is kept: no ad text, advertiser or personal data.")
TABLES = ("meta_top_ads", "social_account_snapshots", "social_post_snapshots")


def _captured_at() -> sa.Column:
    return sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.add_column("marketplace_listing_snapshots", sa.Column("facts", JSONB, nullable=True))
    op.create_table(
        "meta_top_ads",
        sa.Column("captured_on", sa.Date, primary_key=True),
        sa.Column("country", sa.String(2), primary_key=True),
        sa.Column("phrase", sa.String, primary_key=True),  # lower case, as in meta_ad_counts
        sa.Column("ad_id", sa.String(64), primary_key=True),
        sa.Column("page_id", sa.String(64), nullable=True),
        sa.Column("page_name", sa.String(200), nullable=False),
        sa.Column("started_on", sa.Date, nullable=True),
        sa.Column("platforms", ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("ad_variants", sa.Integer, nullable=True),  # how many ads share the creative
        sa.Column("landing_domain", sa.String(255), nullable=True),
        _captured_at(),
    )
    op.create_index("ix_meta_top_ads_phrase_day", "meta_top_ads", ["country", "phrase", "captured_on"])
    op.create_table(
        "social_account_snapshots",
        sa.Column("captured_on", sa.Date, primary_key=True),
        sa.Column("account", sa.String(200), primary_key=True),  # tiktok:@nike, youtube:channel/UC...
        sa.Column("platform", sa.String(40), nullable=False),
        sa.Column("handle", sa.String(120), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("followers", sa.BigInteger, nullable=True),
        sa.Column("following", sa.BigInteger, nullable=True),
        sa.Column("likes", sa.BigInteger, nullable=True),
        sa.Column("post_count", sa.BigInteger, nullable=True),
        sa.Column("verified", sa.Boolean, nullable=True),
        sa.Column("category", sa.String(120), nullable=True),
        sa.Column("bio_link", sa.Text, nullable=True),
        sa.Column("image_url", sa.Text, nullable=True),
        _captured_at(),
    )
    op.create_index("ix_social_account_snapshots_account_day", "social_account_snapshots", ["account", "captured_on"])
    op.create_table(
        "social_post_snapshots",
        sa.Column("captured_on", sa.Date, primary_key=True),
        sa.Column("post_id", sa.String(200), primary_key=True),  # youtube:<video id>
        sa.Column("account", sa.String(200), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("views", sa.BigInteger, nullable=True),
        sa.Column("posted_on", sa.Date, nullable=True),  # from the page's "2 days ago": approximate
        _captured_at(),
    )
    op.create_index("ix_social_post_snapshots_account_day", "social_post_snapshots", ["account", "captured_on"])
    for table in TABLES:
        op.execute(f"GRANT SELECT, INSERT ON {table} TO app_ingestion")
        op.execute(f"GRANT SELECT ON {table} TO app_user, app_admin")
    op.execute("INSERT INTO trend_sources (name, category, status, enabled, legal_basis) "
               f"VALUES ('scrape_social_profiles', 'social', 'STUB', true, '{SOCIAL_BASIS}') ON CONFLICT (name) DO NOTHING")
    op.execute(f"UPDATE trend_sources SET legal_basis = '{META_BASIS}' WHERE name = 'scrape_meta_ads'")


def downgrade() -> None:
    op.execute(f"UPDATE trend_sources SET legal_basis = '{META_BASIS_BEFORE}' WHERE name = 'scrape_meta_ads'")
    op.execute("DELETE FROM trend_sources WHERE name = 'scrape_social_profiles'")
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_column("marketplace_listing_snapshots", "facts")
