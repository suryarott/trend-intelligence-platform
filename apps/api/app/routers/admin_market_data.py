"""Admin -> Market data: what is stored in marketplace_listing_snapshots (migration 0094), per marketplace, country, source and capture day.

GET /admin/market-data    rows per marketplace, country, source and capture day (the last 90 days)

The rows come from the product scraper's files in S3 (apps/ingestion-engine app/connectors/scrape_feed.py: Amazon charts, marketplace
searches) and from our own collectors (Flipkart category pages). The manual CSV upload that India version 1 started with was removed
on 2026-11-08 (owner: the product scraper puts the files in S3 and the platform picks them up); nobody had used it.

Platform admins only. Market data shared by every client of the market (no RLS).
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import MarketplaceListingSnapshot

router = APIRouter(prefix="/admin/market-data", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
SUMMARY_DAYS = 90


class CaptureSummary(BaseModel):
    marketplace: str
    country: str
    source: str
    captured_on: date
    queries: int
    rows: int


@router.get("", response_model=list[CaptureSummary])
async def market_data_summary(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[CaptureSummary]:
    t = MarketplaceListingSnapshot
    rows = await db.execute(
        select(t.marketplace, t.country, t.source, t.captured_on, func.count(func.distinct(t.query)), func.count())
        .where(t.captured_on >= date.today() - timedelta(days=SUMMARY_DAYS))
        .group_by(t.marketplace, t.country, t.source, t.captured_on)
        .order_by(t.captured_on.desc(), t.marketplace)
    )
    return [CaptureSummary(marketplace=m, country=c, source=s, captured_on=d, queries=q, rows=n) for m, c, s, d, q, n in rows.all()]
