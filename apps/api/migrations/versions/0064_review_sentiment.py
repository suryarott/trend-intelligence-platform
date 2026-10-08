"""Buyer sentiment from Amazon reviews: the reviews waiting to be read, and what was read.

Revision ID: 0064_review_sentiment
Revises: 0063_remove_web_scraping_source
Create Date: 2026-10-08

The ingestion engine fetches a small sample of recent Amazon reviews for the best-selling listing of a client phrase (app/connectors/amazon_reviews.py,
off until an admin switches `amazon_reviews` on). The API worker labels them with the LLM (app/tasks/sentiment.py), keeps only the counts and the
praise and complaints per phrase in `phrase_sentiment`, and DELETES the review text: `amazon_review_samples` is a queue, not an archive.
Public marketplace data, the same for every client, so no organization_id and no row-level security (like amazon_listing_snapshots).
The switch is seeded OFF: nothing is bought until an admin turns it on.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0064_review_sentiment"
down_revision: Union[str, None] = "0063_remove_web_scraping_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"


def upgrade() -> None:
    op.create_table(
        "amazon_review_samples",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("asin", sa.String, nullable=False),
        sa.Column("review_id", sa.String, nullable=False),
        sa.Column("rating", sa.SmallInteger, nullable=False),  # 1 to 5 stars
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("reviewed_on", sa.Date, nullable=True),
        sa.Column("collected_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("asin", "review_id", name="uq_review_sample_asin_review"),
    )
    op.create_index("ix_review_samples_phrase", "amazon_review_samples", ["phrase"])
    op.create_table(
        "phrase_sentiment",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("asin", sa.String, nullable=False),  # the listing whose reviews were read
        sa.Column("measured_on", sa.Date, nullable=False),
        sa.Column("reviews_read", sa.Integer, nullable=False),  # sent to the model
        sa.Column("positive", sa.Integer, nullable=False),
        sa.Column("negative", sa.Integer, nullable=False),
        sa.Column("neutral", sa.Integer, nullable=False),
        sa.Column("off_topic", sa.Integer, nullable=False),  # not about the product: not counted in the shares
        sa.Column("avg_stars", sa.Numeric(3, 2), nullable=True),
        sa.Column("star_agreement", sa.Numeric(3, 2), nullable=True),  # share of on-topic reviews where the model's label matched the stars (4-5 / 3 / 1-2)
        sa.Column("praise", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("complaints", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("phrase", "measured_on", name="uq_phrase_sentiment_phrase_day"),
    )
    op.create_index("ix_phrase_sentiment_phrase_day", "phrase_sentiment", ["phrase", "measured_on"])
    op.execute(f"GRANT SELECT, INSERT ON amazon_review_samples TO {INGESTION_ROLE}")
    op.execute(f"GRANT SELECT ON phrase_sentiment TO {INGESTION_ROLE}")
    op.execute("GRANT SELECT, DELETE ON amazon_review_samples TO app_user")
    op.execute("GRANT SELECT, INSERT, UPDATE ON phrase_sentiment TO app_user")
    op.execute("GRANT SELECT ON amazon_review_samples, phrase_sentiment TO app_admin")
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('amazon_reviews', false) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'amazon_reviews'")
    op.execute("REVOKE SELECT ON amazon_review_samples, phrase_sentiment FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON phrase_sentiment FROM app_user")
    op.execute("REVOKE SELECT, DELETE ON amazon_review_samples FROM app_user")
    op.execute(f"REVOKE SELECT ON phrase_sentiment FROM {INGESTION_ROLE}")
    op.execute(f"REVOKE SELECT, INSERT ON amazon_review_samples FROM {INGESTION_ROLE}")
    op.drop_index("ix_phrase_sentiment_phrase_day", table_name="phrase_sentiment")
    op.drop_table("phrase_sentiment")
    op.drop_index("ix_review_samples_phrase", table_name="amazon_review_samples")
    op.drop_table("amazon_review_samples")
