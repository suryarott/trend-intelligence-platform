"""Remove the web_scraping source: the scraper was deleted from the ingestion engine.

Revision ID: 0063_remove_web_scraping_source
Revises: 0062_admin_alerts
Create Date: 2026-10-08

The generic web scraper (Playwright + httpx, pointed at two books.toscrape.com practice pages) has been off since 2026-10-06 and its output,
`staged_products`, was never read by anything but an admin table. The code, the browser dependency and the source's row in Admin -> Sources are
removed. The `staged_products` table and its grants are left as they are: nothing reads or writes it now, and no data is dropped.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0063_remove_web_scraping_source"
down_revision: Union[str, None] = "0062_admin_alerts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'web_scraping'")


def downgrade() -> None:
    op.execute(
        "INSERT INTO trend_sources (name, category, status, enabled, legal_basis) VALUES "
        "('web_scraping', 'search', 'STUB', false, 'Generic scraper against an operator-supplied target list (removed 2026-10-08).') "
        "ON CONFLICT (name) DO NOTHING"
    )
