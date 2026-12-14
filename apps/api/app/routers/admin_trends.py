"""§27.20 Admin Trend Management — the review queue dedup_trends already
populates (app/tasks/detection.py's TrendMergeQueue, Sprint 3-4 retrofit:
"Surfaced to Sprint 9's admin Trend Mgmt review queue; this sprint only
populates it"). This router is that consumer: [Merge]/[Keep Separate]/
[View Evidence].

`trends`/`trend_merge_queue` are platform-wide, no RLS (app/models.py's
module docstring) — the ordinary get_db() session is enough, no app_admin
bypass needed, same as admin_dashboard.py.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import Trend, TrendMergeQueue
from app.tasks.detection import _merge_trends, drop_merged_trends_from_clients

router = APIRouter(prefix="/admin/trends", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")


class ReviewQueueItemResponse(BaseModel):
    id: uuid.UUID
    trend_id: uuid.UUID
    trend_name: str
    candidate_trend_id: uuid.UUID
    candidate_trend_name: str
    similarity: float
    reason: str
    status: str
    created_at: str


@router.get("/review-queue", response_model=list[ReviewQueueItemResponse])
async def get_review_queue(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[ReviewQueueItemResponse]:
    TrendB = Trend.__table__.alias("trend_b")  # noqa: N806 — SQL alias, not a class
    rows = (
        await db.execute(
            select(TrendMergeQueue, Trend.name, TrendB.c.name)
            .join(Trend, Trend.id == TrendMergeQueue.trend_id)
            .join(TrendB, TrendB.c.id == TrendMergeQueue.candidate_trend_id)
            .where(TrendMergeQueue.status == "pending")
            .order_by(TrendMergeQueue.similarity.desc())
        )
    ).all()
    return [
        ReviewQueueItemResponse(
            id=item.id,
            trend_id=item.trend_id,
            trend_name=trend_name,
            candidate_trend_id=item.candidate_trend_id,
            candidate_trend_name=candidate_name,
            similarity=item.similarity,
            reason=item.reason,
            status=item.status,
            created_at=item.created_at.isoformat(),
        )
        for item, trend_name, candidate_name in rows
    ]


async def _get_pending_item(item_id: uuid.UUID, db: AsyncSession) -> TrendMergeQueue:
    item = await db.get(TrendMergeQueue, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review queue item not found")
    if item.status != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Already {item.status}")
    return item


@router.post("/review-queue/{item_id}/merge", response_model=ReviewQueueItemResponse)
async def approve_merge(
    item_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ReviewQueueItemResponse:
    """[Merge] — reuses the exact same _merge_trends() dedup_trends itself
    uses for an auto-merge, so a human-approved merge and an automatic one
    behave identically (unioned evidence, older trend kept canonical,
    §13's own rule — not a second, parallel merge implementation)."""
    item = await _get_pending_item(item_id, db)
    trend_a = await db.get(Trend, item.trend_id)
    trend_b = await db.get(Trend, item.candidate_trend_id)
    if trend_a is None or trend_b is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One of the two trends no longer exists")

    survivor, absorbed = (trend_a, trend_b) if trend_a.created_at <= trend_b.created_at else (trend_b, trend_a)
    await _merge_trends(db, survivor=survivor, absorbed=absorbed)
    item.status = "approved"
    await write_audit_log(
        db, current_user.user_id, action="trend.merge", entity_type="trend_merge_queue", entity_id=item.id,
        details={"survivor_id": str(survivor.id), "absorbed_id": str(absorbed.id), "similarity": item.similarity},
    )
    await db.commit()
    await drop_merged_trends_from_clients()

    return ReviewQueueItemResponse(
        id=item.id,
        trend_id=item.trend_id,
        trend_name=survivor.name if survivor.id == item.trend_id else absorbed.name,
        candidate_trend_id=item.candidate_trend_id,
        candidate_trend_name=survivor.name if survivor.id == item.candidate_trend_id else absorbed.name,
        similarity=item.similarity,
        reason=item.reason,
        status=item.status,
        created_at=item.created_at.isoformat(),
    )


@router.post("/review-queue/{item_id}/keep-separate", response_model=ReviewQueueItemResponse)
async def keep_separate(
    item_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ReviewQueueItemResponse:
    """[Keep Separate] — marks the pair rejected; a future dedup_trends run
    can still re-queue the same pair if their similarity changes, since
    this only touches this one queue row, not the trends themselves."""
    item = await _get_pending_item(item_id, db)
    item.status = "rejected"
    await write_audit_log(
        db, current_user.user_id, action="trend.keep_separate", entity_type="trend_merge_queue", entity_id=item.id,
        details={"trend_id": str(item.trend_id), "candidate_trend_id": str(item.candidate_trend_id)},
    )
    await db.commit()

    trend_a = await db.get(Trend, item.trend_id)
    trend_b = await db.get(Trend, item.candidate_trend_id)
    return ReviewQueueItemResponse(
        id=item.id,
        trend_id=item.trend_id,
        trend_name=trend_a.name if trend_a else "?",
        candidate_trend_id=item.candidate_trend_id,
        candidate_trend_name=trend_b.name if trend_b else "?",
        similarity=item.similarity,
        reason=item.reason,
        status=item.status,
        created_at=item.created_at.isoformat(),
    )
