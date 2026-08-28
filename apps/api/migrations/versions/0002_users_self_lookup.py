"""users RLS: allow self-lookup by verified identity before org is known

Revision ID: 0002_users_self_lookup
Revises: 0001_initial
Create Date: 2026-08-28

Login has to find a user's row before it knows their organization_id —
that's the whole point of logging in. The original 0001 policy only ever
matches organization_id = app.current_org, which is unset at that point, so
login could never find anyone. This widens SELECT visibility with an OR:
"in my current org" OR "this is literally my own row, proven by verified
identity" (app.current_external_auth_id — only ever set server-side from a
checked token claim, see app/auth/identity.py + app/db.py::set_current_identity).
Writes (WITH CHECK) stay org-only — this cannot be used to write into
another tenant's rows, only to discover one's own on the way in.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0002_users_self_lookup"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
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


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON users")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON users
        USING (organization_id = current_setting('app.current_org', true)::uuid)
        WITH CHECK (organization_id = current_setting('app.current_org', true)::uuid)
        """
    )
