"""The weekly brief on Slack and WhatsApp: where each client wants it sent, and what happened on each channel.

Revision ID: 0101_digest_destinations
Revises: 0100_scrape_search_source
Create Date: 2026-11-22

  digest_destinations             a Slack incoming webhook or a WhatsApp number a client's weekly brief also goes to. `target_encrypted`
                                  is Fernet-encrypted (app/crypto.py): a Slack webhook URL is a credential (anyone holding it can post to
                                  the channel), and a phone number is personal data. `target_hint` is the masked form the Reports page
                                  shows; `target_fingerprint` (sha256 of the normalised target) stops the same target being added twice
                                  without decrypting every row. Tenant-scoped (RLS).
  generated_reports.channel_status  per destination, whether the brief went out (app/tasks/reports.py). NULL on reports made before this
                                  migration, and when the client had no destination.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0101_digest_destinations"
down_revision: Union[str, None] = "0100_scrape_search_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON digest_destinations
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.create_table(
        "digest_destinations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("target_encrypted", sa.Text, nullable=False),
        sa.Column("target_hint", sa.String(80), nullable=False),
        sa.Column("target_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('slack', 'whatsapp')", name="ck_digest_destinations_kind"),
        sa.UniqueConstraint("organization_id", "kind", "target_fingerprint", name="uq_digest_destinations_target"),
    )
    op.create_index("ix_digest_destinations_org", "digest_destinations", ["organization_id"])
    op.execute("ALTER TABLE digest_destinations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE digest_destinations FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON digest_destinations TO app_user")
    op.execute("GRANT SELECT ON digest_destinations TO app_admin")
    op.add_column("generated_reports", sa.Column("channel_status", postgresql.JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("generated_reports", "channel_status")
    op.drop_table("digest_destinations")
