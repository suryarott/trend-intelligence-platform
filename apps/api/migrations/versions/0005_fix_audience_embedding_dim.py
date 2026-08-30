"""fix business_profiles.audience_embedding dimension: 1536 -> 384

Revision ID: 0005_fix_audience_embedding_dim
Revises: 0004_fix_rls_empty_string_reset
Create Date: 2026-08-30

0001_initial sized this column for an OpenAI/Voyage-class embedding model
(1536 dims), matching the source blueprint's assumption that one provider
covers the whole AI layer. app/llm.py now splits embeddings out to a local
BAAI/bge-small-en-v1.5 model (see its module docstring), which outputs 384
dims. pgvector enforces the declared dimension exactly, so this would have
failed loudly on the first real write rather than corrupting data — but
better fixed now than discovered mid Sprint 5-6.

No data migration needed: audience_embedding has never been written to
(extract_attributes()/embed_document() aren't wired to any call site yet),
so this is a pure schema correction.
"""

from typing import Sequence, Union

from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0005_fix_audience_embedding_dim"
down_revision: Union[str, None] = "0004_fix_rls_empty_string_reset"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "business_profiles",
        "audience_embedding",
        type_=Vector(384),
        existing_type=Vector(1536),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "business_profiles",
        "audience_embedding",
        type_=Vector(1536),
        existing_type=Vector(384),
        existing_nullable=True,
    )
