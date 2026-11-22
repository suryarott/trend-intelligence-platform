"""Billing: each organisation's plan and subscription state, and the payment-provider events already applied.

Revision ID: 0101_billing_plans
Revises: 0100_scrape_search_source
Create Date: 2026-11-22

Plans are priced by products tracked (docs/Nexsys_Growth_and_Monetization_Plan.pdf section 4); their limits live in app/plans.py.
Every existing organisation becomes a pilot with no end date, so nothing changes for a client when this is deployed: an admin moves
them to a paid plan or gives the pilot an end date (Admin -> Organizations). Stripe (US) and Razorpay (India) send their events to
app/routers/billing.py; billing_events keeps each event's id so a redelivered event is never applied twice. It is a platform table
(no organization_id, no RLS), like trend_sources.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0101_billing_plans"
down_revision: Union[str, None] = "0100_scrape_search_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE organizations
            ADD COLUMN plan text NOT NULL DEFAULT 'pilot'
                CHECK (plan IN ('pilot', 'starter', 'growth', 'scale', 'enterprise')),
            ADD COLUMN billing_status text NOT NULL DEFAULT 'none'
                CHECK (billing_status IN ('none', 'active', 'past_due', 'canceled')),
            ADD COLUMN billing_provider text CHECK (billing_provider IN ('stripe', 'razorpay')),
            ADD COLUMN billing_customer_id text,
            ADD COLUMN billing_subscription_id text,
            ADD COLUMN trial_ends_at timestamptz,
            ADD COLUMN current_period_end timestamptz,
            ADD COLUMN billing_event_at timestamptz
        """
    )
    op.execute(
        """
        CREATE TABLE billing_events (
            provider text NOT NULL,
            event_id text NOT NULL,
            event_type text NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (provider, event_id)
        )
        """
    )
    op.execute("GRANT SELECT, INSERT ON billing_events TO app_user")
    op.execute("GRANT SELECT ON billing_events TO app_admin")


def downgrade() -> None:
    op.execute("DROP TABLE billing_events")
    op.execute(
        """
        ALTER TABLE organizations
            DROP COLUMN plan, DROP COLUMN billing_status, DROP COLUMN billing_provider, DROP COLUMN billing_customer_id,
            DROP COLUMN billing_subscription_id, DROP COLUMN trial_ends_at, DROP COLUMN current_period_end, DROP COLUMN billing_event_at
        """
    )
