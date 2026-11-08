"""The product scraper's `search` source (its adapters/search.py, 2026-11-07) in Admin -> Sources with its legal basis.

Revision ID: 0099_scrape_search_source
Revises: 0098_rank_tracker_phase2
Create Date: 2026-11-07

The scraper searches the day's keywords (this platform's output/keywords file) on the top shopping sites of each market and publishes
s3://<bucket>/scrape/search/dt=<day>/. The engine loads each result as a marketplace_listing_snapshots row (page_type search); its price
drops and stock-outs arrive in the signals file as scrape_search. Starts ON like the other scraper sources (one switch, scrape_feed,
turns the feed on). Legal basis: per site in the scraper's crawler/sites.csv; the owner accepted the risk on every site whose robots.txt
disallows search (decision 2026-11-07).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0099_scrape_search_source"
down_revision: Union[str, None] = "0098_rank_tracker_phase2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BASIS = ("Our scraper: public, logged-out search result pages of the top shopping sites of each market (amazon.com, walmart.com, "
         "ebay.com, etsy.com, wayfair.com; amazon.in, flipkart.com, ajio.com, croma.com, nykaa.com), read by a browser through a "
         "residential proxy or through Firecrawl. Each site''s basis is in the scraper''s crawler/sites.csv: Amazon''s terms forbid "
         "automated access and several sites'' robots.txt disallow search; the owner accepts the risk (decisions 2026-11-02 and "
         "2026-11-07). No login, no CAPTCHA solving; a blocking site is rested for the day, never forced; short facts only.")


def upgrade() -> None:
    op.execute("INSERT INTO trend_sources (name, category, status, enabled, legal_basis) "
               f"VALUES ('scrape_search', 'marketplace', 'STUB', true, '{BASIS}') ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'scrape_search'")
