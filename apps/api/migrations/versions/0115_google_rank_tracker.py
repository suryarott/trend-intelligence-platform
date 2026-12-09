"""Google rank tracker (docs/SEO_RANK_PLAN.md, part B): the client's website, Google's results for its phrases, and rank events by surface.

Revision ID: 0115_google_rank_tracker
Revises: 0114_listing_changes
Create Date: 2026-12-09

  organizations.website_domain  the client's own website (example.com, no scheme or path), set in the Rank tracker by a client admin.
                                Google ranks are worked out only for a client that set it.
  collector_google_phrases      the phrases of the clients that set a website, published by the API (app/tasks/client_keywords.py) like
                                collector_rank_phrases: phrase only, never an organisation or a website.
  google_serp_snapshots         Google's organic results for a phrase on a day (DataForSEO SERP API), from the ingestion engine. Market
                                data, platform-wide, no RLS: a phrase two clients share is read once.
  rank_events.surface           amazon | google: which search a rank event is about. The unique key gains it.
  platform switch               `google_rank_tracker`, seeded OFF: the read is paid (about $0.0018 a phrase a read at depth 30).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0115_google_rank_tracker"
down_revision: Union[str, None] = "0114_listing_changes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("website_domain", sa.String(253), nullable=True))

    op.create_table(
        "collector_google_phrases",
        sa.Column("phrase", sa.String(100), primary_key=True),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON collector_google_phrases TO app_user")
    op.execute("GRANT SELECT ON collector_google_phrases TO app_ingestion, app_admin")

    op.create_table(
        "google_serp_snapshots",
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("depth", sa.Integer, nullable=False),
        sa.Column("results", postgresql.JSONB, nullable=False),  # [{rank, position, domain, url, title}] organic, in order
        sa.Column("features", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"),  # other blocks on the page
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("captured_on", "phrase", name="pk_google_serp_snapshots"),
    )
    op.create_index("ix_google_serp_phrase_day", "google_serp_snapshots", ["phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON google_serp_snapshots TO app_ingestion")
    op.execute("GRANT SELECT ON google_serp_snapshots TO app_user, app_admin")

    op.add_column("rank_events", sa.Column("surface", sa.String(10), nullable=False, server_default="amazon"))
    op.create_check_constraint("ck_rank_events_surface", "rank_events", "surface IN ('amazon', 'google')")
    op.drop_constraint("uq_rank_events_capture", "rank_events", type_="unique")
    op.create_unique_constraint("uq_rank_events_capture", "rank_events", ["product_id", "phrase", "captured_on", "kind", "surface"])

    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('google_rank_tracker', false) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'google_rank_tracker'")
    op.execute("DELETE FROM rank_events WHERE surface = 'google'")
    op.drop_constraint("uq_rank_events_capture", "rank_events", type_="unique")
    op.create_unique_constraint("uq_rank_events_capture", "rank_events", ["product_id", "phrase", "captured_on", "kind"])
    op.drop_constraint("ck_rank_events_surface", "rank_events", type_="check")
    op.drop_column("rank_events", "surface")
    op.drop_table("google_serp_snapshots")
    op.drop_table("collector_google_phrases")
    op.drop_column("organizations", "website_domain")
