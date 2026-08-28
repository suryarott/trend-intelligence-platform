"""grant app_user INSERT/UPDATE on organizations

Revision ID: 0003_grant_organizations_write
Revises: 0002_users_self_lookup
Create Date: 2026-08-28

0001 only granted SELECT on organizations/roles to app_user, treating them
as shared reference data. That's right for roles (a fixed, admin-managed
catalog) but wrong for organizations — /auth/signup has to create one for
every new tenant. organizations carries no organization_id column of its
own (it IS the tenant root), so it has no RLS policy to widen here; this is
purely a missing grant, not a tenant-isolation question.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0003_grant_organizations_write"
down_revision: Union[str, None] = "0002_users_self_lookup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def upgrade() -> None:
    op.execute(f"GRANT INSERT, UPDATE ON organizations TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT, UPDATE ON organizations FROM {APP_ROLE}")
