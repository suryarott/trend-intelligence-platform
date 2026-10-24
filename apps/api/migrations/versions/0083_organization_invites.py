"""Team invites: a client admin invites a colleague into their organisation (the pilot's second user no longer lands in an empty
organisation of their own).

Revision ID: 0083_organization_invites
Revises: 0082_inventory_supplier
Create Date: 2026-10-23

An invite is a link with a random token; only the token's SHA-256 is stored. Signing up through the link joins the inviting
organisation with the invited role. Holding the link is the proof, not an email claim: Clerk session tokens carry no email here
(see app/routers/auth.py SignupRequest).

Tenant-isolated like every client table, with one extra way in for the sign-up that does not know its organisation yet: a row is
also visible when its token_hash equals app.invite_token_hash, which only the server sets, from the token the caller presented.
Writes stay organisation-only, so accepting an invite happens after the session is scoped to the invite's organisation.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0083_organization_invites"
down_revision: Union[str, None] = "0082_inventory_supplier"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organization_invites",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column("invited_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("accepted_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('client_admin', 'client_manager', 'viewer')", name="ck_organization_invites_role"),
    )
    op.create_index("ix_organization_invites_org", "organization_invites", ["organization_id"])
    op.execute("ALTER TABLE organization_invites ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE organization_invites FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON organization_invites
        USING (
            organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid
            OR token_hash = NULLIF(current_setting('app.invite_token_hash', true), '')
        )
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON organization_invites TO app_user")
    op.execute("GRANT SELECT ON organization_invites TO app_admin")


def downgrade() -> None:
    op.drop_table("organization_invites")
