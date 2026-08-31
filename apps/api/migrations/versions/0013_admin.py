"""Sprint 9: admin/reports infra — trend_sources, job_runs,
scheduled_reports, generated_reports, scoring_rules.created_by, the
reserved platform pseudo-org, and the app_admin (BYPASSRLS) role.

Revision ID: 0013_admin
Revises: 0012_alerts
Create Date: 2026-09-08

See app/models.py's module docstring for the full reasoning: platform-scope
users (super_admin/platform_admin) belong to one reserved pseudo-org rather
than requiring a schema change to `users`; app_admin is a THIRD Postgres
role (extending migration 0001's "two roles, on purpose"), NOSUPERUSER,
BYPASSRLS, SELECT-only, granted only on the tables the new Admin Client
Management screen genuinely needs a cross-tenant read on.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_admin"
down_revision: Union[str, None] = "0012_alerts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"
ADMIN_ROLE = "app_admin"
ADMIN_ROLE_PASSWORD = "app_admin_local_pw"  # local-dev-only, see migration 0001's same note


def _create_tenant_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY tenant_isolation ON {table}
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )


def upgrade() -> None:
    # --- app_admin role: NOSUPERUSER, BYPASSRLS, read-only ------------------
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{ADMIN_ROLE}') THEN
                CREATE ROLE {ADMIN_ROLE} LOGIN PASSWORD '{ADMIN_ROLE_PASSWORD}' BYPASSRLS;
            END IF;
        END
        $$;
        """
    )
    # SELECT-only, and only on the tables Admin Client Management actually
    # reads cross-tenant (per-org product count, business-profile presence,
    # user count) — never INSERT/UPDATE/DELETE, and no blanket schema grant.
    op.execute(f"GRANT SELECT ON organizations, products, business_profiles, users TO {ADMIN_ROLE}")

    # --- reserved platform pseudo-org ---------------------------------------
    # Every platform-scope user (super_admin/platform_admin) belongs to this
    # one row — see app/models.py's module docstring. status='platform' so
    # Admin Client Management's org listing can filter it out with
    # `WHERE status != 'platform'` (it's not a real client).
    op.execute(
        """
        INSERT INTO organizations (name, status)
        VALUES ('Platform Operations', 'platform')
        """
    )

    # --- scoring_rules.created_by --------------------------------------------
    op.add_column(
        "scoring_rules",
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON scoring_rules TO {APP_ROLE}")

    # --- trend_sources (platform-wide) ---------------------------------------
    op.create_table(
        "trend_sources",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("name", sa.String, nullable=False, unique=True),
        sa.Column("category", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="STUB"),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("last_success_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("error_rate", sa.Numeric, nullable=True),
        sa.Column("consecutive_failures", sa.Integer, nullable=False, server_default="0"),
        sa.Column("legal_basis", sa.Text, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON trend_sources TO {APP_ROLE}")
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis) VALUES
            ('seed_list_editorial', 'curated', 'UP', true,
             'Illustrative curated content, not scraped — see app/ingestion/seed_list.py'),
            ('seed_list_industry_newsletter', 'curated', 'UP', true,
             'Illustrative curated content, not scraped — see app/ingestion/seed_list.py'),
            ('google_trends', 'search', 'STUB', false,
             'No official public API; pytrends (unofficial scraper) carries ToS risk — blocked pending a licensed provider decision (e.g. SerpApi). See app/connectors/google_trends.py.'),
            ('reddit', 'social', 'STUB', false,
             'Gated on a licensing/API-terms review that has not happened yet. See app/connectors/reddit.py.')
        """
    )

    # --- job_runs (platform-wide) --------------------------------------------
    op.create_table(
        "job_runs",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("job_name", sa.String, nullable=False),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("status", sa.String, nullable=False, server_default="running"),
        sa.Column("duration_seconds", sa.Numeric, nullable=True),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column("result_json", postgresql.JSONB, nullable=True),
    )
    op.create_index("ix_job_runs_name_started", "job_runs", ["job_name", "started_at"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON job_runs TO {APP_ROLE}")

    # --- scheduled_reports / generated_reports (tenant-scoped) ---------------
    op.create_table(
        "scheduled_reports",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("cadence", sa.String, nullable=False, server_default="weekly"),
        sa.Column("day_of_week", sa.Integer, nullable=False, server_default="0"),
        sa.Column("hour", sa.Integer, nullable=False, server_default="8"),
        sa.Column("active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("last_sent_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_scheduled_reports_org", "scheduled_reports", ["organization_id"])
    _create_tenant_rls("scheduled_reports")

    op.create_table(
        "generated_reports",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column(
            "scheduled_report_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("scheduled_reports.id"), nullable=True
        ),
        sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("period_end", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("format", sa.String, nullable=False, server_default="html"),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("email_status", sa.String, nullable=False),
        sa.Column("generated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_generated_reports_org", "generated_reports", ["organization_id"])
    _create_tenant_rls("generated_reports")

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON scheduled_reports, generated_reports TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON generated_reports")
    op.drop_table("generated_reports")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON scheduled_reports")
    op.drop_table("scheduled_reports")
    op.drop_table("job_runs")
    op.drop_table("trend_sources")
    op.drop_column("scoring_rules", "created_by")
    op.execute("DELETE FROM organizations WHERE status = 'platform'")
    op.execute(f"REVOKE SELECT ON organizations, products, business_profiles, users FROM {ADMIN_ROLE}")
