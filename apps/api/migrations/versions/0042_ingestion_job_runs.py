"""Let the ingestion engine record its collector runs in job_runs.

Revision ID: 0042_ingestion_job_runs
Revises: 0041_product_enrichments
Create Date: 2026-10-03

app_ingestion could only insert into the two staging tables. A source
enabled in Admin -> Sources but missing credentials skipped silently, so
Admin -> Monitoring showed nothing for collectors. Same shared,
platform-wide job_runs table as migration 0028 gave app_forecasting, but
INSERT only: the engine writes one finished row per run (app/job_runs.py)
and never reads or updates.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0042_ingestion_job_runs"
down_revision: Union[str, None] = "0041_product_enrichments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"


def upgrade() -> None:
    op.execute(f"GRANT INSERT ON job_runs TO {INGESTION_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ON job_runs FROM {INGESTION_ROLE}")
