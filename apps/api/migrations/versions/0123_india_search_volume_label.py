"""India's stored search volumes said "Google (US)": say "Google (IN)".

Revision ID: 0123_india_search_volume_label
Revises: 0122_remove_dead_sources
Create Date: 2026-12-26

The figures were always India's (the engine asked for location 2356); only the sentence had the market fixed as US. The
engine now writes its own market. Runs on the India server's database only (MARKET=IN); each market has its own database.
No signal needs a new embedding: it is of the phrase alone (app/signal_text.py).
"""

from typing import Sequence, Union

from alembic import op

from app.config import settings

revision: str = "0123_india_search_volume_label"
down_revision: Union[str, None] = "0122_remove_dead_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WRONG, RIGHT = "searches on Google (US) via DataForSEO", "searches on Google (IN) via DataForSEO"


def upgrade() -> None:
    if settings.market != "IN":
        return
    for table, column in (("raw_signals", "raw_text"), ("staged_raw_signals", "raw_text"), ("trend_aliases", "alias_text")):
        op.execute(f"UPDATE {table} SET {column} = replace({column}, '{WRONG}', '{RIGHT}') WHERE {column} LIKE '%{WRONG}%'")


def downgrade() -> None:
    pass  # the old label was wrong
