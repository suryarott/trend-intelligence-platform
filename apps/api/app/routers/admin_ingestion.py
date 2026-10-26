"""Admin visibility into the separate ingestion-engine service — the one
thing this app can observe about it is what shows up in staged_raw_signals
(migration 0017) and what app/tasks/staged_ingestion.py
did with it, so that's exactly what this router reads. No live status
call to the engine itself exists (this app has no channel to reach it —
see that module's own docstring on why a quiet cycle can't be scored
either way).
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.ingestion.sources import ENGINE_SOURCES
from app.models import CollectorScrapeTarget, CompetitorProductSnapshot, RawSignal, StagedRawSignal, TrendSource

router = APIRouter(prefix="/admin/ingestion", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")


class SourceSummary(BaseModel):
    name: str
    status: str
    enabled: bool
    last_success_at: str | None
    staged_pending: int
    signals_ingested_24h: int


class StagedSignalRow(BaseModel):
    id: str
    source: str
    raw_text: str
    engagement: int | None
    scraped_at: str
    processed_at: str | None


class StoreCounts(BaseModel):
    """The Firecrawl competitor stores (Admin -> Stores)."""
    approved: int
    pending: int
    blocked: int  # approved, but dropped by the collector after repeated refusals or a robots.txt disallow
    products_read_7d: int  # product snapshots written in the last 7 days


class IngestionOverviewResponse(BaseModel):
    sources: list[SourceSummary]
    recent_staged_signals: list[StagedSignalRow]
    stores: StoreCounts


@router.get("", response_model=IngestionOverviewResponse)
async def get_ingestion_overview(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> IngestionOverviewResponse:
    since = datetime.now(timezone.utc) - timedelta(hours=24)

    sources: list[SourceSummary] = []
    for name in ENGINE_SOURCES:
        source_row = await db.scalar(select(TrendSource).where(TrendSource.name == name))
        pending = await db.scalar(
            select(func.count())
            .select_from(StagedRawSignal)
            .where(StagedRawSignal.source == name, StagedRawSignal.processed_at.is_(None))
        )
        ingested_24h = await db.scalar(
            select(func.count())
            .select_from(RawSignal)
            .where(RawSignal.source == name, RawSignal.ingested_at >= since)
        )
        sources.append(
            SourceSummary(
                name=name,
                status=source_row.status if source_row else "STUB",
                enabled=source_row.enabled if source_row else False,
                last_success_at=source_row.last_success_at.isoformat() if source_row and source_row.last_success_at else None,
                staged_pending=pending or 0,
                signals_ingested_24h=ingested_24h or 0,
            )
        )

    staged_signal_rows = (
        (
            await db.execute(
                select(StagedRawSignal).where(StagedRawSignal.source.in_(ENGINE_SOURCES)).order_by(StagedRawSignal.scraped_at.desc()).limit(25)
            )
        )
        .scalars()
        .all()
    )
    targets = CollectorScrapeTarget
    counts = dict((await db.execute(select(targets.status, func.count()).where(targets.blocked_at.is_(None)).group_by(targets.status))).all())
    stores = StoreCounts(
        approved=counts.get("approved", 0), pending=counts.get("pending", 0),
        blocked=await db.scalar(select(func.count()).where(targets.status == "approved", targets.blocked_at.is_not(None))) or 0,
        products_read_7d=await db.scalar(
            select(func.count()).select_from(CompetitorProductSnapshot).where(CompetitorProductSnapshot.captured_at >= datetime.now(timezone.utc) - timedelta(days=7))
        ) or 0,
    )
    return IngestionOverviewResponse(
        stores=stores,
        sources=sources,
        recent_staged_signals=[
            StagedSignalRow(
                id=str(r.id), source=r.source, raw_text=r.raw_text, engagement=r.engagement,
                scraped_at=r.scraped_at.isoformat(), processed_at=r.processed_at.isoformat() if r.processed_at else None,
            )
            for r in staged_signal_rows
        ],
    )
