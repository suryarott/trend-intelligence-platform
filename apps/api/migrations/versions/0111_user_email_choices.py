"""Each user chooses which organization emails they get: alert emails and the weekly report, both on by default (as before).

Revision ID: 0111_user_email_choices
Revises: 0110_scrape_jobs
Create Date: 2026-12-09

Until now every active user of an organization got every alert email and the weekly report (app/email.py
org_notification_recipients). Set by each user for themselves on the Alerts and Reports pages (PATCH /auth/me/emails).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0111_user_email_choices"
down_revision: Union[str, None] = "0110_scrape_jobs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email_alerts", sa.Boolean, nullable=False, server_default="true"))
    op.add_column("users", sa.Column("email_reports", sa.Boolean, nullable=False, server_default="true"))


def downgrade() -> None:
    op.drop_column("users", "email_reports")
    op.drop_column("users", "email_alerts")
