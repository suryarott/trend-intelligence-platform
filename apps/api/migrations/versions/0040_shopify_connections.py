"""shopify_connections — one Shopify store per organization, connected
through our Shopify app's OAuth install flow.

Revision ID: 0040_shopify_connections
Revises: 0039_product_image_url
Create Date: 2026-09-27

Replaces "one store per deployment" (settings.shopify_*) as the way a
client's orders reach sales_history. That env-var path still works for
the one pilot store it was built for; this table is how every other
client connects their own store from the Sales Data screen.

Tokens are stored encrypted (Fernet, app/crypto.py, key from
INTEGRATION_ENCRYPTION_KEY), never in plaintext. Shopify issues expiring
offline tokens to new apps (1-hour access token, 90-day refresh token),
so both halves and their expiry times are kept.

Tenant-scoped with the standard RLS policy. app_admin gets SELECT so the
Shopify compliance webhooks (which identify a store, not an org) can look
up which org a shop belongs to; the write that follows runs as app_user
under that org's tenant context.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0040_shopify_connections"
down_revision: Union[str, None] = "0039_product_image_url"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"
ADMIN_ROLE = "app_admin"


def upgrade() -> None:
    op.create_table(
        "shopify_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False,
            unique=True,
        ),
        sa.Column("shop_domain", sa.String, nullable=False, unique=True),  # xxx.myshopify.com
        sa.Column("access_token_encrypted", sa.Text, nullable=False),
        sa.Column("access_token_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),  # NULL = non-expiring
        sa.Column("refresh_token_encrypted", sa.Text, nullable=True),
        sa.Column("refresh_token_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("scopes", sa.String, nullable=True),
        sa.Column("status", sa.String, nullable=False, server_default="active"),  # active | error | revoked
        sa.Column("last_synced_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("connected_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.execute("ALTER TABLE shopify_connections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE shopify_connections FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON shopify_connections
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON shopify_connections TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON shopify_connections TO {ADMIN_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON shopify_connections FROM {ADMIN_ROLE}")
    op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON shopify_connections FROM {APP_ROLE}")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON shopify_connections")
    op.drop_table("shopify_connections")
