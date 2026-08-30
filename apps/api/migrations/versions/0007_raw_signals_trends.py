"""raw_signals + trends + trend_merge_queue (Sprint 3-4: ingestion & detection)

Revision ID: 0007_raw_signals_trends
Revises: 0006_products_catalog_uploads
Create Date: 2026-08-31

Deliberately NO row-level security here, unlike every other table added so
far — see app/models.py's module docstring. Trends are detected once
across the whole signal corpus and matched to every org's catalog later
(Sprint 5-6); they are platform data, not any one tenant's, so there is no
organization_id to scope a policy on. app_user still needs explicit
grants though: same lesson as 0006's comment — don't assume
0001_initial's ALTER DEFAULT PRIVILEGES covers tables created by a later
migration.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0007_raw_signals_trends"
down_revision: Union[str, None] = "0006_products_catalog_uploads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def upgrade() -> None:
    # trends before raw_signals: raw_signals.trend_id FKs into it.
    op.create_table(
        "trends",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="active"),
        sa.Column("merged_into_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=True),
        sa.Column("trend_type", sa.String, nullable=True),
        sa.Column("category", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("centroid_embedding", Vector(384), nullable=True),
        sa.Column("source_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("signal_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
        ),
    )
    op.create_index("ix_trends_status", "trends", ["status"])

    op.create_table(
        "raw_signals",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("external_id", sa.String, nullable=True),
        sa.Column("raw_text", sa.Text, nullable=False),
        sa.Column("language", sa.String, nullable=True),
        sa.Column("is_spam", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("embedding", Vector(384), nullable=True),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=True),
        sa.Column("ingested_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_raw_signals_trend_id", "raw_signals", ["trend_id"])
    # Partial unique index, not a table-wide UNIQUE constraint: external_id
    # is null for sources that don't have one, and NULLs never conflict with
    # each other under a plain UNIQUE anyway — but being explicit that this
    # is a dedup key scoped to (source, external_id) pairs that actually
    # have one documents the intent, and is required for the ON CONFLICT
    # clause the seed-list ingester uses.
    op.create_index(
        "ix_raw_signals_source_external_id",
        "raw_signals",
        ["source", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )
    # Only meaningful once a signal is actually ready to be clustered.
    op.create_index(
        "ix_raw_signals_unclustered",
        "raw_signals",
        ["trend_id"],
        postgresql_where=sa.text("trend_id IS NULL AND is_spam = false AND embedding IS NOT NULL"),
    )

    op.create_table(
        "trend_merge_queue",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column(
            "candidate_trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False
        ),
        sa.Column("similarity", sa.Float, nullable=False),
        sa.Column("reason", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="pending"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )

    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON trends, raw_signals, trend_merge_queue TO {APP_ROLE}"
    )


def downgrade() -> None:
    op.drop_table("trend_merge_queue")
    op.drop_table("raw_signals")
    op.drop_table("trends")
