"""initial schema: organizations, roles, users, business_profiles + RLS

Revision ID: 0001_initial
Revises:
Create Date: 2026-08-28

Implements §30.2 (Sprint 0 tables) and §25.6 / BR-009 (row-level tenant
isolation). Creates a non-superuser `app_user` role for the API/worker to
connect as — RLS policies do nothing against the `postgres` superuser used
by migrations, since superusers and table owners bypass RLS by default.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Local-dev-only credential — replaced by a Secrets Manager-issued value in
# every non-local environment per §25.6. Never reuse this password outside
# a laptop's docker-compose.
APP_ROLE = "app_user"
APP_ROLE_PASSWORD = "app_user_local_pw"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # --- Runtime role, scoped for RLS (see module docstring) -------------
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_ROLE_PASSWORD}';
            END IF;
        END
        $$;
        """
    )

    # --- Tables ------------------------------------------------------------
    op.create_table(
        "roles",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("name", sa.String, nullable=False, unique=True),
        sa.Column("scope", sa.String, nullable=False),
    )

    op.create_table(
        "organizations",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("industry", sa.String, nullable=True),
        sa.Column("primary_market", sa.String, nullable=True),
        sa.Column("price_position", sa.String, nullable=True),
        sa.Column("status", sa.String, nullable=False, server_default="active"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "users",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id"),
            nullable=False,
        ),
        sa.Column("email", sa.String, nullable=False, unique=True),
        sa.Column("external_auth_id", sa.String, nullable=True),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("roles.id"), nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="active"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_users_organization_id", "users", ["organization_id"])

    op.create_table(
        "business_profiles",
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id"),
            primary_key=True,
        ),
        sa.Column("audience_description", sa.Text, nullable=True),
        sa.Column("audience_embedding", Vector(1536), nullable=True),
        sa.Column("geography", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("price_position", sa.String, nullable=True),
        sa.Column("brand_constraints", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("competitors", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )

    # --- Row-level security (BR-009, defense in depth per §25.6) -----------
    for table in ("users", "business_profiles"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (organization_id = current_setting('app.current_org', true)::uuid)
            WITH CHECK (organization_id = current_setting('app.current_org', true)::uuid)
            """
        )

    # --- Grants for the runtime role ---------------------------------------
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON organizations, roles TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON users, business_profiles TO {APP_ROLE}")
    # Future tables created by the migration role auto-grant to app_user too,
    # so later sprints don't need to remember this step per-migration.
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )

    # --- Seed roles (§34) ---------------------------------------------------
    op.execute(
        """
        INSERT INTO roles (name, scope) VALUES
            ('super_admin', 'platform'),
            ('platform_admin', 'platform'),
            ('client_admin', 'client'),
            ('client_manager', 'client'),
            ('viewer', 'client')
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON business_profiles")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON users")
    op.drop_table("business_profiles")
    op.drop_table("users")
    op.drop_table("organizations")
    op.drop_table("roles")
    op.execute(f"DROP ROLE IF EXISTS {APP_ROLE}")
