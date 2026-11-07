"""Admin -> Stores: the competitor store domains that may be read (migration 0091; the product scraper reads the approved ones, and
apps/ingestion-engine app/connectors/scrape_feed.py loads its reads back). Competitor domains clients type in their business profile arrive as `pending`; an admin approves or
rejects them, or adds a domain by hand (approved at once). Only approved stores are read. allow_stealth (the anti-bot proxy), use_llm (AI
extraction, 5 credits a page) and unblocking a store the collector dropped are admin decisions too. Every change is written to the audit log.
The credit summary feeds the plan decision: a month budget that stops runs two months in a row is the sign to weigh a bigger plan."""

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db, get_db
from app.models import BusinessProfile, CollectorScrapeTarget, JobRun

router = APIRouter(prefix="/admin/stores", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
Status = Literal["pending", "approved", "rejected"]

_DOMAIN = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


def store_domain(text: str | None) -> str | None:
    """A store address or bare domain -> its domain, lower case, without "www." ("https://www.Allbirds.com/x" -> "allbirds.com").
    None for a plain name ("Allbirds"), an IP address or anything with a port or a user name."""
    text = (text or "").strip().lower()
    text = re.sub(r"^https?://", "", text).split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].rstrip(".")
    text = text.removeprefix("www.")
    return text if _DOMAIN.match(text) else None


async def publish_competitor_domains(db: AsyncSession, competitors: list[str] | None) -> None:
    """Competitors a client typed that are domains become `pending` stores (a known domain is left as it is). Plain names are listed on
    Admin -> Stores for an admin to find the domain. The caller commits."""
    domains = {d for d in map(store_domain, competitors or []) if d}
    if domains:
        await db.execute(pg_insert(CollectorScrapeTarget).values([{"domain": d, "source": "client", "status": "pending"} for d in sorted(domains)])
                         .on_conflict_do_nothing(index_elements=["domain"]))


class StoreOut(BaseModel):
    id: str
    domain: str
    kind: str
    status: str
    source: str
    allow_stealth: bool
    use_llm: bool
    product_url_pattern: str | None
    locale_path: str | None
    suggested_name: str | None
    notes: str | None
    robots_allows: bool | None
    robots_checked_at: datetime | None
    last_crawled_at: datetime | None
    product_count: int | None
    consecutive_failures: int
    last_error: str | None
    blocked_at: datetime | None
    unfinished: bool  # a read the budgets cut short resumes next run
    credits_30d: int  # Firecrawl credits its reads cost in the last 30 days (from the collector's job runs)


class StoresOut(BaseModel):
    counts: dict[str, int]  # status -> stores, plus "blocked" (approved but dropped by the collector)
    credits_30d: int
    credits_this_month: int
    budget_stops: dict[str, int]  # runs the month credit budget stopped: this_month, last_month
    stores: list[StoreOut]
    competitor_names: list[str]  # names clients typed without a domain: an admin can look them up and add the store


class StoreAdd(BaseModel):
    domain: str = Field(min_length=1, max_length=300)  # a store address, or the bare domain
    notes: str | None = Field(default=None, max_length=1000)


class StoreUpdate(BaseModel):
    status: Status | None = None
    allow_stealth: bool | None = None
    use_llm: bool | None = None
    product_url_pattern: str | None = Field(default=None, max_length=300)  # "" clears it
    locale_path: str | None = Field(default=None, max_length=60)  # "" clears it
    notes: str | None = Field(default=None, max_length=1000)
    unblock: bool = False  # clear what the collector recorded when it dropped the store, so the next run tries again


def _out(t: CollectorScrapeTarget, credits: dict[str, int]) -> StoreOut:
    return StoreOut(
        id=str(t.id), domain=t.domain, kind=t.kind, status=t.status, source=t.source, allow_stealth=t.allow_stealth, use_llm=t.use_llm,
        product_url_pattern=t.product_url_pattern, locale_path=t.locale_path, suggested_name=t.suggested_name, notes=t.notes,
        robots_allows=t.robots_allows, robots_checked_at=t.robots_checked_at, last_crawled_at=t.last_crawled_at, product_count=t.product_count,
        consecutive_failures=t.consecutive_failures, last_error=t.last_error, blocked_at=t.blocked_at, unfinished=t.crawl_cursor is not None,
        credits_30d=credits.get(t.domain, 0),
    )


async def _store_days(db: AsyncSession, since: datetime) -> dict[str, dict]:
    """The product scraper's store days from `since` on, as the feed loader (collect_scrape_feed) last recorded each: {day: {domains:
    {domain: {credits, ...}}, credits_used, stopped}}. The loader re-reads recent days, so a day counts once, at its latest record."""
    rows = (await db.execute(select(JobRun.result_json).where(JobRun.job_name == "collect_scrape_feed", JobRun.started_at >= since)
                             .order_by(JobRun.started_at))).scalars()
    days: dict[str, dict] = {}
    for result in rows:
        days.update((result or {}).get("stores") or {})
    return {day: v for day, v in days.items() if day >= since.date().isoformat()}


async def _credits_by_domain(db: AsyncSession) -> dict[str, int]:
    credits: dict[str, int] = {}
    for day in (await _store_days(db, datetime.now(timezone.utc) - timedelta(days=30))).values():
        for domain, store in (day.get("domains") or {}).items():
            credits[domain] = credits.get(domain, 0) + int(store.get("credits") or 0)
    return credits


async def _month_summary(db: AsyncSession) -> tuple[int, dict[str, int]]:
    """Firecrawl credits the store reads used this calendar month (UTC), and on how many days the month budget stopped Firecrawl calls,
    this month and last."""
    now = datetime.now(timezone.utc)
    this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_month = (this_month - timedelta(days=1)).replace(day=1)
    used, stops = 0, {"this_month": 0, "last_month": 0}
    for day, result in (await _store_days(db, last_month)).items():
        current = day >= this_month.date().isoformat()
        used += int(result.get("credits_used") or 0) if current else 0
        if result.get("stopped") == "month budget":
            stops["this_month" if current else "last_month"] += 1
    return used, stops


@router.get("", response_model=StoresOut)
async def list_stores(
    status_: Status | None = Query(None, alias="status"),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> StoresOut:
    query = select(CollectorScrapeTarget)
    if status_:
        query = query.where(CollectorScrapeTarget.status == status_)
    rows = (await db.execute(query.order_by(CollectorScrapeTarget.status, CollectorScrapeTarget.domain))).scalars().all()
    counts = dict((await db.execute(select(CollectorScrapeTarget.status, func.count()).group_by(CollectorScrapeTarget.status))).all())
    blocked = await db.scalar(select(func.count()).where(CollectorScrapeTarget.status == "approved", CollectorScrapeTarget.blocked_at.is_not(None)))
    credits = await _credits_by_domain(db)
    month_credits, budget_stops = await _month_summary(db)
    # Every client's competitor list (BYPASSRLS read): the plain names, the ones without a domain to queue.
    lists = (await admin_db.execute(select(BusinessProfile.competitors).where(BusinessProfile.competitors.is_not(None)))).scalars().all()
    names = sorted({" ".join(n.split())[:120] for names in lists for n in names if n and n.strip() and store_domain(n) is None}, key=str.lower)
    return StoresOut(counts={**{s: counts.get(s, 0) for s in ("pending", "approved", "rejected")}, "blocked": blocked or 0},
                     credits_30d=sum(credits.values()), credits_this_month=month_credits, budget_stops=budget_stops,
                     stores=[_out(t, credits) for t in rows], competitor_names=names[:200])


@router.post("", response_model=StoreOut, status_code=status.HTTP_201_CREATED)
async def add_store(
    payload: StoreAdd,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> StoreOut:
    domain = store_domain(payload.domain)
    if domain is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter a store's address or domain, e.g. https://www.allbirds.com or allbirds.com.")
    row = await db.scalar(select(CollectorScrapeTarget).where(CollectorScrapeTarget.domain == domain))
    if row is None:
        row = CollectorScrapeTarget(domain=domain, status="approved", source="admin", notes=payload.notes)
        db.add(row)
    else:  # a client already suggested it, or it was added before: adding it again approves it
        row.status, row.updated_at = "approved", datetime.now(timezone.utc)
        row.notes = payload.notes or row.notes
    await db.flush()
    await write_audit_log(db, current_user.user_id, action="store.add", entity_type="collector_scrape_target", entity_id=row.id, details={"domain": domain})
    await db.commit()
    await db.refresh(row)
    return _out(row, {})


@router.patch("/{store_id}", response_model=StoreOut)
async def update_store(
    store_id: uuid.UUID,
    payload: StoreUpdate,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> StoreOut:
    row = await db.get(CollectorScrapeTarget, store_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such store")
    changes = payload.model_dump(exclude_unset=True, exclude={"unblock"})
    if changes.get("product_url_pattern"):
        try:
            re.compile(changes["product_url_pattern"])
        except re.error as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"The product link pattern is not a valid regular expression: {exc}") from None
    for field in ("product_url_pattern", "locale_path", "notes"):
        if field in changes:
            changes[field] = (changes[field] or "").strip() or None
    for field, value in changes.items():
        setattr(row, field, value)
    if payload.unblock:
        row.blocked_at, row.consecutive_failures, row.last_error = None, 0, None
        changes["unblock"] = True
    if not changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nothing to change")
    row.updated_at = datetime.now(timezone.utc)
    action = f"store.{payload.status}" if payload.status else "store.unblock" if payload.unblock else "store.update"
    await write_audit_log(db, current_user.user_id, action=action, entity_type="collector_scrape_target", entity_id=row.id,
                          details={"domain": row.domain, **{k: v for k, v in changes.items()}})
    await db.commit()
    await db.refresh(row)
    return _out(row, await _credits_by_domain(db))
