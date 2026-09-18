"""Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — the new Admin panel Sprint
13's data-sufficiency tracking feeds: per org, how many weeks of sales
history exist and whether apps/forecasting-engine's forecast_outcomes
job has started logging predicted-vs-actual pairs for it yet. This is
what Sprint 16's model-training go/no-go signal (Sprint 15) will read
from a human, not an automated gate — a Platform Admin looking at this
screen decides when pilot orgs are ready, the same "human-in-the-loop,
never automatic" principle BR-010 already applies to weight changes.

Cross-tenant by nature (every org's own sales_history span, in one
screen) — same reasoning as admin_organizations.py's product-count query:
no single app_user session's RLS context could ever produce this, so this
router reads through get_admin_db() (app_admin, BYPASSRLS, SELECT-only —
migration 0013, widened for these three tables by migration 0028)
throughout.
"""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db
from app.models import ForecastOutcome, Organization, SalesHistory

router = APIRouter(prefix="/admin/data-sufficiency", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")

# apps/forecasting-engine/app/jobs/forecast_outcomes.py's own
# MINIMUM_WEEKS_FOR_OUTCOME_TRACKING, duplicated rather than imported —
# this service never imports that one's code (no cross-service coupling,
# same principle app/db.py's own near-duplicated set_tenant()/session()
# helpers already establish). Keep these two numbers in sync by hand if
# either ever changes; §6 of the plan doc already flags the number itself
# as an open item pending a real statistical basis, not a constant either
# side treats as settled.
MINIMUM_WEEKS_FOR_OUTCOME_TRACKING = 8


class DataSufficiencyRow(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    weeks_of_history: float
    sufficient: bool
    forecast_outcomes_active: bool


@router.get("", response_model=list[DataSufficiencyRow])
async def list_data_sufficiency(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> list[DataSufficiencyRow]:
    orgs = (
        (await admin_db.execute(select(Organization).where(Organization.status != "platform")))
        .scalars()
        .all()
    )
    if not orgs:
        return []
    org_ids = [o.id for o in orgs]

    date_range_rows = (
        await admin_db.execute(
            select(
                SalesHistory.organization_id,
                func.min(SalesHistory.sale_date),
                func.max(SalesHistory.sale_date),
            )
            .where(SalesHistory.organization_id.in_(org_ids))
            .group_by(SalesHistory.organization_id)
        )
    ).all()
    date_ranges = {row[0]: (row[1], row[2]) for row in date_range_rows}
    orgs_with_outcomes = set(
        (
            await admin_db.execute(
                select(ForecastOutcome.organization_id)
                .where(ForecastOutcome.organization_id.in_(org_ids))
                .distinct()
            )
        )
        .scalars()
        .all()
    )

    rows = []
    for org in orgs:
        date_range = date_ranges.get(org.id)
        weeks = (date_range[1] - date_range[0]).days / 7 if date_range else 0.0
        rows.append(
            DataSufficiencyRow(
                organization_id=org.id,
                organization_name=org.name,
                weeks_of_history=round(weeks, 1),
                sufficient=weeks >= MINIMUM_WEEKS_FOR_OUTCOME_TRACKING,
                forecast_outcomes_active=org.id in orgs_with_outcomes,
            )
        )
    return rows
