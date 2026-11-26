"""Meta Ad Library: the brands running Facebook and Instagram ads for each client phrase (apps/ingestion-engine app/connectors/meta_ad_library.py).

Revision ID: 0104_meta_ad_library
Revises: 0103_signal_entity_index
Create Date: 2026-11-26

  meta_ad_searches    one row per (day, country, phrase) searched, with the number of ads read and the result count the Library reports,
                      so a search that found no ads reads as "no brands advertising", never as "not searched".
  meta_ad_snapshots   the active ads of each search: ad id, the advertiser's page id and name, the day it started and the platforms. Never
                      the ad's text or media.
Market data, platform-wide: no organization_id, no RLS (like amazon_sponsored_snapshots). The Admin switch `meta_ads` is seeded OFF: the
search is paid (treg), so nothing is bought until an admin turns it on.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0104_meta_ad_library"
down_revision: Union[str, None] = "0103_signal_entity_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meta_ad_searches",
        sa.Column("captured_on", sa.Date, primary_key=True),
        sa.Column("country", sa.String(2), primary_key=True),
        sa.Column("phrase", sa.String, primary_key=True),
        sa.Column("ads_returned", sa.Integer, nullable=False),
        sa.Column("reported_total", sa.Integer, nullable=True),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_meta_ad_searches_phrase_day", "meta_ad_searches", ["country", "phrase", "captured_on"])
    op.create_table(
        "meta_ad_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("ad_id", sa.String(64), nullable=False),
        sa.Column("page_id", sa.String(64), nullable=True),
        sa.Column("page_name", sa.String(200), nullable=False),
        sa.Column("started_on", sa.Date, nullable=True),
        sa.Column("platforms", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("captured_on", "country", "phrase", "ad_id", name="uq_meta_ad_capture"),
    )
    op.create_index("ix_meta_ad_snapshots_phrase_day", "meta_ad_snapshots", ["country", "phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON meta_ad_searches, meta_ad_snapshots TO app_ingestion")
    op.execute("GRANT SELECT ON meta_ad_searches, meta_ad_snapshots TO app_user, app_admin")
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('meta_ads', false) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'meta_ads'")
    op.drop_table("meta_ad_snapshots")
    op.drop_table("meta_ad_searches")
