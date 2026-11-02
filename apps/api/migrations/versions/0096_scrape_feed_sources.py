"""The product scraper's daily feed (apps/ingestion-engine app/connectors/scrape_feed.py): its four sources in Admin -> Sources with
their legal basis, the Admin switch `scrape_feed` (seeded OFF), and 'scraper' as a marketplace_listing_snapshots source.

Revision ID: 0096_scrape_feed_sources
Revises: 0095_flipkart_switch
Create Date: 2026-11-02

The scraper (repo product-scraper) reads public, logged-out pages from its own server and publishes days to
s3://<bucket>/scrape/<source>/dt=<day>/. The sources start ON in Admin -> Sources so one switch turns the feed on; each can then be
turned off on its own. Legal basis: the owner's decisions of 2026-11-02 (the scraper's docs/UPSCALE_PLAN.md D3, D12).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0096_scrape_feed_sources"
down_revision: Union[str, None] = "0095_flipkart_switch"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACCEPTED = "the owner accepts the risk (decision 2026-11-02); a blocked page is rested and reported, never forced; short facts only"
SOURCES = [
    ("scrape_generic_product", "marketplace",
     "Our scraper: public, logged-out product listing pages the team adds. Amazon''s terms forbid automated access and "
     f"{ACCEPTED}. Other retailers: per site, pending the owner''s decision. Only price-drop and stock-out signals reach this platform."),
    ("scrape_amazon_charts", "marketplace",
     "Our scraper: Amazon New Releases charts, public and logged out, plain HTTP with an honest user agent. Amazon''s terms forbid "
     f"automated access; {ACCEPTED}."),
    ("scrape_youtube_search", "social",
     "Our scraper: YouTube search results (this week''s uploads), public and logged out. robots.txt disallows /results (advisory, the "
     f"owner''s decision) and YouTube''s terms forbid automated access; {ACCEPTED}. Titles kept as a snippet of at most 200 characters."),
    ("scrape_pinterest_trends", "search",
     "Our scraper: Pinterest Trends'' public top trending searches (the page''s own JSON, no login, no cookies). Pinterest''s terms "
     f"forbid scraping without permission; {ACCEPTED}."),
]


def upgrade() -> None:
    values = ", ".join(f"('{name}', '{category}', 'STUB', true, '{basis}')" for name, category, basis in SOURCES)
    op.execute(f"INSERT INTO trend_sources (name, category, status, enabled, legal_basis) VALUES {values} ON CONFLICT (name) DO NOTHING")
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('scrape_feed', false) ON CONFLICT (name) DO NOTHING")
    op.execute("ALTER TABLE marketplace_listing_snapshots DROP CONSTRAINT ck_marketplace_listings_source")
    op.execute("ALTER TABLE marketplace_listing_snapshots ADD CONSTRAINT ck_marketplace_listings_source "
               "CHECK (source IN ('upload', 'collector', 'apify', 'scraper'))")


def downgrade() -> None:
    op.execute("DELETE FROM marketplace_listing_snapshots WHERE source = 'scraper'")
    op.execute("ALTER TABLE marketplace_listing_snapshots DROP CONSTRAINT ck_marketplace_listings_source")
    op.execute("ALTER TABLE marketplace_listing_snapshots ADD CONSTRAINT ck_marketplace_listings_source "
               "CHECK (source IN ('upload', 'collector', 'apify'))")
    op.execute("DELETE FROM platform_switches WHERE name = 'scrape_feed'")
    op.execute("DELETE FROM trend_sources WHERE name IN (" + ", ".join(f"'{n}'" for n, _, _ in SOURCES) + ")")
