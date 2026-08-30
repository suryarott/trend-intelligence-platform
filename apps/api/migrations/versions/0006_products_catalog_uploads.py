"""products + catalog_uploads (Sprint 1-2: onboarding & catalog)

Revision ID: 0006_products_catalog_uploads
Revises: 0005_fix_audience_embedding_dim
Create Date: 2026-08-30

Implements §9/§10 (catalog upload) and the row-level CSV error reporting
called out in the Sprint 1-2 exit criteria. Same RLS pattern as
0001_initial's users/business_profiles: both tables are tenant-scoped,
FORCE ROW LEVEL SECURITY so even the table owner can't bypass it, and
app_user gets explicit read/write grants (superuser/owner bypass RLS by
default, so testing through anything but app_user would pass even if the
policy were broken — see scripts/rls_smoke_test.py).

Revision id shortened from the first pass ("0006_products_and_catalog_uploads",
33 chars) — alembic_version.version_num is VARCHAR(32); the longer id
made the final `UPDATE alembic_version` fail mid-transaction, which
rolled the whole migration back cleanly (transactional DDL) rather than
leaving the tables half-created. No data was ever at risk; just the
revision id needed to be shorter.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_products_catalog_uploads"
down_revision: Union[str, None] = "0005_fix_audience_embedding_dim"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("category", sa.String, nullable=True),
        sa.Column("tags", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("attributes", postgresql.JSONB, nullable=True),
        sa.Column("source", sa.String, nullable=False, server_default="manual"),
        sa.Column("external_id", sa.String, nullable=True),
        sa.Column("status", sa.String, nullable=False, server_default="active"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
        ),
    )
    op.create_index("ix_products_organization_id", "products", ["organization_id"])

    op.create_table(
        "catalog_uploads",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id"),
            nullable=False,
        ),
        sa.Column("filename", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="pending"),
        sa.Column("total_rows", sa.Integer, nullable=True),
        sa.Column("success_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("errors", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index("ix_catalog_uploads_organization_id", "catalog_uploads", ["organization_id"])

    for table in ("products", "catalog_uploads"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
            WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
            """
        )

    # New tables aren't covered by 0001_initial's ALTER DEFAULT PRIVILEGES if that
    # only applied to objects created by the same role going forward in the same
    # session context — grant explicitly rather than assume it carried over.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON products, catalog_uploads TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON catalog_uploads")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON products")
    op.drop_table("catalog_uploads")
    op.drop_table("products")
