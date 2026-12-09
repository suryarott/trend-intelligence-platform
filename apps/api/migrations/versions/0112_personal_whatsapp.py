"""WhatsApp for the weekly brief becomes personal: each number belongs to the user who added it for themselves, with their consent.

Revision ID: 0112_personal_whatsapp
Revises: 0111_user_email_choices
Create Date: 2026-12-09

Until now an editor could add any phone number for the whole organization, and nothing recorded that its owner agreed. WhatsApp
(Meta) requires the recipient's own opt-in, so a number is now added only by its owner, who ticks a consent box: user_id is that
user, opted_in_at when they agreed. A number goes when its owner removes it, leaves the organization (no send to a removed user),
or the user row is deleted (cascade). Slack destinations stay organization-wide: user_id and opted_in_at are null for them.

Existing WhatsApp rows have no recorded consent and are deleted (there were none in either market on 2026-12-09).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0112_personal_whatsapp"
down_revision: Union[str, None] = "0111_user_email_choices"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DELETE FROM digest_destinations WHERE kind = 'whatsapp'")
    op.add_column("digest_destinations", sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True))
    op.add_column("digest_destinations", sa.Column("opted_in_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_digest_destinations_whatsapp_is_personal", "digest_destinations",
        "kind <> 'whatsapp' OR (user_id IS NOT NULL AND opted_in_at IS NOT NULL)")
    # One WhatsApp number per user.
    op.create_index("uq_digest_destinations_user_whatsapp", "digest_destinations", ["user_id"], unique=True,
                    postgresql_where=sa.text("kind = 'whatsapp'"))


def downgrade() -> None:
    op.drop_index("uq_digest_destinations_user_whatsapp", table_name="digest_destinations")
    op.drop_constraint("ck_digest_destinations_whatsapp_is_personal", "digest_destinations", type_="check")
    op.drop_column("digest_destinations", "opted_in_at")
    op.drop_column("digest_destinations", "user_id")
