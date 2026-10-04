"""Retire opportunities that no longer match anything the client sells or watches.

An opportunity exists because a trend matched one of the client's products or
market ideas. When that stops being true (the client picks different industries,
which removes the market ideas of the old ones; deletes a product; or a threshold
change drops the match) the opportunity used to stay on the board forever.

Such an opportunity becomes status 'expired': hidden from the board, Relevant
Trends, alerts, reports and pilot metrics, but kept, with its explanation, so
nothing is lost. Only 'active' ones expire: a client's own 'acted' and 'dismissed'
decisions and their ratings are history and are left alone. If the match returns,
the scoring job turns an expired opportunity back to 'active'
(app/tasks/opportunity.py::_upsert_opportunity).
"""

from __future__ import annotations

import uuid

from sqlalchemy import exists, update

from app.models import Opportunity, TrendProductMapping

EXPIRED = "expired"


async def expire_orphaned_opportunities(db, organization_id: uuid.UUID) -> int:
    """Expire the organisation's active opportunities that have no mapped product left.
    The caller has set the tenant and commits. Returns how many were expired."""
    still_matched = exists().where(
        TrendProductMapping.trend_id == Opportunity.trend_id,
        TrendProductMapping.organization_id == organization_id,
    )
    result = await db.execute(
        update(Opportunity)
        .where(Opportunity.organization_id == organization_id, Opportunity.status == "active", ~still_matched)
        .values(status=EXPIRED)
    )
    return result.rowcount or 0
