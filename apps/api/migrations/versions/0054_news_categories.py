"""news_articles.categories: which product categories an article is about.

Revision ID: 0054_news_categories
Revises: 0053_news_articles
Create Date: 2026-10-04

Set by the classify_news task (apps/api/app/tasks/news.py) with the LLM classifier,
using CATEGORY_TAXONOMY. NULL = not classified yet (also where a failed call is
left to be retried); an empty array = classified, about no product category
("Consumer confidence sags to a 12-year low"). The embedding classifier was tried
first and rejected: on 80 real headlines every score fell between 0.43 and 0.67, and
right and wrong labels overlapped, so no threshold separated them.

app_user can update only this column, nothing else on the table.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0054_news_categories"
down_revision: Union[str, None] = "0053_news_articles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("news_articles", sa.Column("categories", postgresql.ARRAY(sa.String), nullable=True))
    op.execute("GRANT UPDATE (categories) ON news_articles TO app_user")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (categories) ON news_articles FROM app_user")
    op.drop_column("news_articles", "categories")
