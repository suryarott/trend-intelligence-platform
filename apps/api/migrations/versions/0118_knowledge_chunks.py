"""Ask (docs/RAG_PLAN.md, phase 1): knowledge_chunks, the cards Ask searches.

Revision ID: 0118_knowledge_chunks
Revises: 0117_merge_queue_one_per_pair
Create Date: 2026-12-10

One row per trend, recent news article, best-seller list and client product (app/knowledge.py builds them, app/tasks/knowledge.py
keeps them in step). organization_id NULL is market-wide data every client may read; a client's own product carries its
organization, and RLS shows it to that organization only. Each market has its own database, so a card never crosses markets.

embedding: bge-small-en-v1.5 (384 dims, app/llm.py) with an HNSW index for cosine search. tsv: Postgres full-text on title and body
with the 'simple' configuration (no English stemming), so brand names and India's Hinglish words match as written.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0118_knowledge_chunks"
down_revision: Union[str, None] = "0117_merge_queue_one_per_pair"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Market-wide rows (organization_id NULL) are readable by every client; a client's own rows by that client only.
POLICY = """
    CREATE POLICY tenant_isolation ON knowledge_chunks
    USING (organization_id IS NULL OR organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id IS NULL OR organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("source_id", sa.String(250), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("url", sa.Text, nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("embed_hash", sa.String(64), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column("tsv", postgresql.TSVECTOR, sa.Computed("to_tsvector('simple', title || ' ' || body)", persisted=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("source_type", "source_id", name="uq_knowledge_chunks_source"),
        sa.CheckConstraint("source_type IN ('trend', 'news', 'bestseller', 'product')", name="ck_knowledge_chunks_source_type"),
    )
    op.create_index("ix_knowledge_chunks_org", "knowledge_chunks", ["organization_id"])
    op.execute("CREATE INDEX ix_knowledge_chunks_embedding ON knowledge_chunks USING hnsw (embedding vector_cosine_ops)")
    op.execute("CREATE INDEX ix_knowledge_chunks_tsv ON knowledge_chunks USING gin (tsv)")
    op.execute("ALTER TABLE knowledge_chunks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE knowledge_chunks FORCE ROW LEVEL SECURITY")
    op.execute(POLICY)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_chunks TO app_user")
    op.execute("GRANT SELECT ON knowledge_chunks TO app_admin")


def downgrade() -> None:
    op.drop_table("knowledge_chunks")
