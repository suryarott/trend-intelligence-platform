"""Meta ad counts from the product scraper: how many Facebook and Instagram ads are active for a keyword, per country and day, and the
scraper's `meta_ads` source in Admin -> Sources.

Revision ID: 0107_meta_ad_counts
Revises: 0106_bestseller_products
Create Date: 2026-12-02

Filled by the ingestion engine from the scraper's `meta_ads` feed (its adapters/meta_ads.py, feed v6, both markets): the count Meta's public
Ad Library shows for a keyword, no ad text, advertiser or personal data. Free, so it is read before the paid brand search (treg,
meta_ad_searches): a phrase the scraper counted 0 ads for has no brands to list and is not bought. app/meta_ads.py shows the count beside
the brands. Market data shared by every client: no organisation id, no row-level security.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0107_meta_ad_counts"
down_revision: Union[str, None] = "0106_bestseller_products"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BASIS = ("Our scraper: the count of active ads Meta''s public Ad Library shows for a keyword, logged out (library facebook-gql-scraper), "
         "the day''s top 25 keywords per market. Only the count is kept: no ad text, advertiser or personal data.")


def upgrade() -> None:
    op.create_table(
        "meta_ad_counts",
        sa.Column("captured_on", sa.Date, primary_key=True),
        sa.Column("country", sa.String(2), primary_key=True),  # US, IN
        sa.Column("phrase", sa.String, primary_key=True),  # lower case, as the scraper searched it
        sa.Column("ad_count", sa.Integer, nullable=False),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("country = upper(country) AND ad_count >= 0", name="ck_meta_ad_counts_values"),
    )
    op.create_index("ix_meta_ad_counts_phrase_day", "meta_ad_counts", ["country", "phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON meta_ad_counts TO app_ingestion")
    op.execute("GRANT SELECT ON meta_ad_counts TO app_user, app_admin")
    op.execute("INSERT INTO trend_sources (name, category, status, enabled, legal_basis) "
               f"VALUES ('scrape_meta_ads', 'social', 'STUB', true, '{BASIS}') ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'scrape_meta_ads'")
    op.drop_index("ix_meta_ad_counts_phrase_day", table_name="meta_ad_counts")
    op.drop_table("meta_ad_counts")
