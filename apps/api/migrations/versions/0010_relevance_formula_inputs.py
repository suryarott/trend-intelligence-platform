"""Trend audience/geography/price-band + raw_signals.has_purchase_intent
(Sprint 5-6: real infrastructure for §18/§19's formula inputs, not proxies)

Revision ID: 0010_relevance_formula_inputs
Revises: 0009_client_graph_relevance
Create Date: 2026-09-03

Separate from 0009 on purpose: 0009 is client graph + mapping tables,
this is specifically the columns app/tasks/relevance.py's Strength/
Relevance scoring needs — trend.audience_embedding/geography/price_band
(§19: audience_overlap, geography_fit, price_position_fit) and
raw_signals.has_purchase_intent (§18: commercial_intent). All four are
lazily populated on first need (app/tasks/relevance.py), not backfilled
here.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0010_relevance_formula_inputs"
down_revision: Union[str, None] = "0009_client_graph_relevance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("trends", sa.Column("audience_embedding", Vector(384), nullable=True))
    op.add_column("trends", sa.Column("geography", postgresql.ARRAY(sa.String), nullable=True))
    op.add_column("trends", sa.Column("price_band", sa.String, nullable=True))
    op.add_column("raw_signals", sa.Column("has_purchase_intent", sa.Boolean, nullable=True))


def downgrade() -> None:
    op.drop_column("raw_signals", "has_purchase_intent")
    op.drop_column("trends", "price_band")
    op.drop_column("trends", "geography")
    op.drop_column("trends", "audience_embedding")
