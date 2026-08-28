"""fix RLS policies: guard against custom GUC reset-to-empty-string

Revision ID: 0004_fix_rls_empty_string_reset
Revises: 0003_grant_organizations_write
Create Date: 2026-08-28

Real bug hit while testing the auth scaffold, not a hypothetical: SQLAlchemy
pools connections, so the same physical Postgres backend serves many
requests over its lifetime. `SET LOCAL app.current_org = '...'` is
transaction-scoped and reverts at COMMIT/ROLLBACK — but once a custom GUC
has been set at least once on a backend, Postgres reverts it to an EMPTY
STRING on later transactions, not NULL as `current_setting(name, true)`
returns for a GUC that was truly never touched. `''::uuid` then raises
`invalid input syntax for type uuid`, which surfaced as a 500 on the very
first request to reuse a connection after a signup on that same connection
had called set_tenant(). NULLIF(..., '') treats "never set" and "reset to
empty" as the same "no tenant context" case.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0004_fix_rls_empty_string_reset"
down_revision: Union[str, None] = "0003_grant_organizations_write"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON business_profiles")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON business_profiles
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON users")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON users
        USING (
            organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid
            OR external_auth_id = NULLIF(current_setting('app.current_external_auth_id', true), '')
        )
        WITH CHECK (
            organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON business_profiles")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON business_profiles
        USING (organization_id = current_setting('app.current_org', true)::uuid)
        WITH CHECK (organization_id = current_setting('app.current_org', true)::uuid)
        """
    )

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON users")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON users
        USING (
            organization_id = current_setting('app.current_org', true)::uuid
            OR external_auth_id = current_setting('app.current_external_auth_id', true)
        )
        WITH CHECK (
            organization_id = current_setting('app.current_org', true)::uuid
        )
        """
    )
