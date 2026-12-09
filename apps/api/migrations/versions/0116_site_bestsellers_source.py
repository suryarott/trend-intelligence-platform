"""The product scraper's `site_bestsellers` source in Admin -> Sources: other sites' own best-selling lists per department.

Revision ID: 0116_site_bestsellers_source
Revises: 0115_google_rank_tracker
Create Date: 2026-12-05

The scraper (its adapters/site_bestsellers.py) reads page 1 of each site's search for a department sorted by the site's own best-selling or
popularity order (Flipkart, Myntra, Snapdeal for India; Target, Best Buy for the US), each department once a week. The ingestion engine
puts them in marketplace_listing_snapshots (page_type bestseller, marketplace = the site, query = the department code), the table that
already takes Amazon's charts, so no new table. app/category_market.py reads them for the market analysis in Trending by category.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0116_site_bestsellers_source"
down_revision: Union[str, None] = "0115_google_rank_tracker"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BASIS = ("Our scraper: public, logged-out search pages sorted by each site''s own best-selling order, page 1, each department once a week. "
         "Each site''s basis (robots.txt and the owner''s decision of 2026-11-07) is in the scraper''s crawler/sites.csv; a blocked page "
         "is reported, never forced; short facts only.")


def upgrade() -> None:
    op.execute("INSERT INTO trend_sources (name, category, status, enabled, legal_basis) "
               f"VALUES ('scrape_site_bestsellers', 'marketplace', 'STUB', true, '{BASIS}') ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM marketplace_listing_snapshots WHERE source = 'scraper' AND page_type = 'bestseller' AND marketplace <> 'amazon'")
    op.execute("DELETE FROM trend_sources WHERE name = 'scrape_site_bestsellers'")
