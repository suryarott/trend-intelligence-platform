"""Admin visibility into the separate ingestion-engine service — the one
thing this app can observe about it is what shows up in staged_raw_signals
/staged_products (migration 0017) and what app/tasks/staged_ingestion.py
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
from app.models import RawSignal, StagedProduct, StagedRawSignal, TrendSource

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


class StagedProductRow(BaseModel):
    id: str
    source: str
    name: str
    price: float | None
    currency: str | None
    category: str | None
    product_url: str | None
    image_url: str | None
    scraped_at: str


class IngestionOverviewResponse(BaseModel):
    sources: list[SourceSummary]
    recent_staged_signals: list[StagedSignalRow]
    recent_staged_products: list[StagedProductRow]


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
    staged_product_rows = (
        (
            await db.execute(
                select(StagedProduct).where(StagedProduct.source.in_(ENGINE_SOURCES)).order_by(StagedProduct.scraped_at.desc()).limit(25)
            )
        )
        .scalars()
        .all()
    )

    return IngestionOverviewResponse(
        sources=sources,
        recent_staged_signals=[
            StagedSignalRow(
                id=str(r.id), source=r.source, raw_text=r.raw_text, engagement=r.engagement,
                scraped_at=r.scraped_at.isoformat(), processed_at=r.processed_at.isoformat() if r.processed_at else None,
            )
            for r in staged_signal_rows
        ],
        recent_staged_products=[
            StagedProductRow(
                id=str(p.id), source=p.source, name=p.name,
                price=float(p.price) if p.price is not None else None, currency=p.currency,
                category=p.category, product_url=p.product_url, image_url=p.image_url,
                scraped_at=p.scraped_at.isoformat(),
            )
            for p in staged_product_rows
        ],
    )
