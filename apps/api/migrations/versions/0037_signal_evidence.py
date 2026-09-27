"""Signal evidence: URL, publish time, query, separate metrics, and collector
provenance on staged_raw_signals and raw_signals; plus the grant that lets
the ingestion engine honour the admin source toggle.

Revision ID: 0037_signal_evidence
Revises: 0036_demand_signal_snapshots
Create Date: 2026-09-27

Why: a signal used to be only (source, external_id, raw_text, engagement)
plus the time WE ingested it. That meant:
  - no way to open the post a trend is based on (no URL);
  - lifecycle bucketed by ingestion time, so an old post picked up today
    (live: the YouTube Actor returned a 2022 video, X a 2024 tweet) counted
    as a new mention today — backfill looked like a spike;
  - one engagement number mixing likes, comments and shares with no way to
    tell them apart;
  - no record of which query found the item or which collector run it came
    from, so a result couldn't be traced or reproduced.

All new columns are nullable: seed_list and several keyword sources have no
URL or publish time, and rows ingested before this migration keep NULLs
(consumers fall back to ingested_at). raw_signals also gets observed_at —
when the collector saw the item (the staged row's scraped_at) — distinct
from ingested_at, when this app's pipeline processed it.

app_ingestion gains SELECT on trend_sources (only), so a disabled source
stops being COLLECTED — and, for Apify, billed — not just consumed.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0037_signal_evidence"
down_revision: Union[str, None] = "0036_demand_signal_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"

_EVIDENCE_COLUMNS = (
    ("url", sa.Text),
    ("published_at", sa.TIMESTAMP(timezone=True)),
    ("query", sa.Text),
    ("metrics", postgresql.JSONB),
    ("collector", sa.String),
    ("collector_run_id", sa.String),
    ("query_set_version", sa.String),
)


def upgrade() -> None:
    for table in ("staged_raw_signals", "raw_signals"):
        for name, type_ in _EVIDENCE_COLUMNS:
            op.add_column(table, sa.Column(name, type_, nullable=True))
    op.add_column("raw_signals", sa.Column("observed_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.create_index("ix_raw_signals_trend_id_published_at", "raw_signals", ["trend_id", "published_at"])
    op.execute(f"GRANT SELECT ON trend_sources TO {INGESTION_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON trend_sources FROM {INGESTION_ROLE}")
    op.drop_index("ix_raw_signals_trend_id_published_at", table_name="raw_signals")
    op.drop_column("raw_signals", "observed_at")
    for table in ("staged_raw_signals", "raw_signals"):
        for name, _ in reversed(_EVIDENCE_COLUMNS):
            op.drop_column(table, name)
