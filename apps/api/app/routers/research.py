"""Market Research — Google Trends for any product idea, for the client's own
catalogue or something they are thinking of investing in.

POST /research/reports runs (or re-reads) one report; the paid step is a
single DataForSEO call ($0.011), so a repeat of the same search by the same
organisation inside the cache window is served from research_reports for
free, and an organisation may create at most
settings.research_reports_per_org_per_day new ones a day.
"""

import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.config import settings
from app.connectors.dataforseo_trends import (
    TrendsAPI,
    TrendsAPIError,
    TrendsNotConfiguredError,
    parse_report,
)
from app.db import get_db
from app.llm import get_llm_client
from app.models import ResearchReport
from app.query_relevance import clean_rising_queries

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/research", tags=["research"])

# DataForSEO location codes, checked against its free locations list.
LOCATIONS: dict[str, int | None] = {
    "worldwide": None, "US": 2840, "GB": 2826, "CA": 2124, "AU": 2036, "IN": 2356, "DE": 2276,
}
MAX_KEYWORDS = 5
MAX_KEYWORD_LENGTH = 100


class ReportRequest(BaseModel):
    keywords: list[str] = Field(min_length=1, max_length=MAX_KEYWORDS)
    location: Literal["worldwide", "US", "GB", "CA", "AU", "IN", "DE"] = settings.market
    time_range: Literal["past_90_days", "past_12_months", "past_5_years"] = "past_12_months"

    @field_validator("keywords")
    @classmethod
    def _clean(cls, keywords: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in keywords:
            word = " ".join(raw.split())
            if len(word) > MAX_KEYWORD_LENGTH:
                raise ValueError(f"Keywords are limited to {MAX_KEYWORD_LENGTH} characters.")
            if word and word.lower() not in {c.lower() for c in cleaned}:
                cleaned.append(word)
        if not cleaned:
            raise ValueError("Enter at least one keyword.")
        return cleaned


class ReportSummary(BaseModel):
    id: uuid.UUID
    keywords: list[str]
    location: str
    time_range: str
    created_at: datetime

    class Config:
        from_attributes = True


class ReportResponse(ReportSummary):
    report: dict
    cached: bool = False


def _response(row: ResearchReport, cached: bool = False) -> ReportResponse:
    return ReportResponse(
        id=row.id, keywords=row.keywords, location=row.location, time_range=row.time_range,
        created_at=row.created_at, report=row.report, cached=cached,
    )


async def _checked(row: ResearchReport) -> None:
    """Takes the rising searches that are not about the report's phrase out of the stored report, once (app/query_relevance.py): Google lists
    "what time is the super bowl 2026" under "slow feeder dog bowl". The caller commits. A report is still shown if the check fails."""
    try:
        if await clean_rising_queries(row.report, row.keywords, get_llm_client()):
            flag_modified(row, "report")
    except Exception:  # noqa: BLE001
        logger.exception("could not check the rising searches of report %s", row.id)


def _cache_key(keywords: list[str], location: str, time_range: str) -> str:
    raw = json.dumps([[k.lower() for k in keywords], location, time_range])
    return hashlib.sha256(raw.encode()).hexdigest()


@router.post("/reports", response_model=ReportResponse)
async def create_report(
    payload: ReportRequest,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ReportResponse:
    key = _cache_key(payload.keywords, payload.location, payload.time_range)
    now = datetime.now(timezone.utc)

    fresh = await db.scalar(
        select(ResearchReport)
        .where(
            ResearchReport.organization_id == current_user.organization_id,
            ResearchReport.cache_key == key,
            ResearchReport.created_at >= now - timedelta(hours=settings.research_cache_hours),
        )
        .order_by(ResearchReport.created_at.desc())
        .limit(1)
    )
    if fresh is not None:
        await _checked(fresh)
        response = _response(fresh, cached=True)
        await db.commit()
        return response

    today = await db.scalar(
        select(func.count()).select_from(ResearchReport).where(
            ResearchReport.organization_id == current_user.organization_id,
            ResearchReport.created_at >= now - timedelta(days=1),
        )
    )
    if today >= settings.research_reports_per_org_per_day:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Daily limit of {settings.research_reports_per_org_per_day} new research reports reached; "
            "reports you already ran are still available below.",
        )

    try:
        result, cost = await TrendsAPI().explore(payload.keywords, LOCATIONS[payload.location], payload.time_range)
        try:
            report = parse_report(result, payload.keywords)
        except TrendsAPIError:
            raise
        except Exception as exc:  # noqa: BLE001 — an answer in a shape we did not expect
            logger.exception("market research: unreadable Google Trends answer for %s", payload.keywords)
            raise TrendsAPIError("Google Trends answered, but in a form we could not read. Try fewer keywords or another time range.") from exc
    except TrendsNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except TrendsAPIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    row = ResearchReport(
        organization_id=current_user.organization_id, cache_key=key, keywords=payload.keywords,
        location=payload.location, time_range=payload.time_range, report=report, cost_usd=cost,
        requested_by=current_user.user_id,
    )
    db.add(row)
    await db.flush()  # fills id/created_at; a refresh after commit would lose the tenant setting (RLS)
    await _checked(row)
    response = _response(row)
    await db.commit()
    return response


@router.get("/reports", response_model=list[ReportSummary])
async def list_reports(
    _: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> list[ResearchReport]:
    """The 20 most recent reports (RLS limits them to the caller's org)."""
    return list((await db.scalars(select(ResearchReport).order_by(ResearchReport.created_at.desc()).limit(20))).all())


@router.get("/reports/{report_id}", response_model=ReportResponse)
async def get_report(
    report_id: uuid.UUID, _: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> ReportResponse:
    row = await db.get(ResearchReport, report_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Report not found")
    await _checked(row)
    response = _response(row, cached=True)
    await db.commit()  # saves the cleaned list, so an old report is checked once
    return response
