"""Admin → Scraping: send keywords or a bulk file to the scraping service (apps/scraping-service), watch the job, and take the results.

The service fetches a page for each keyword (the target's url_template with {keyword} filled in) or each address, through rotating proxies,
reads the CSS selectors given and keeps short values. This router only forwards: the service validates the target and refuses unsafe
addresses. Platform admins only; every job started, cancelled or deleted is written to the audit log.
"""

import json
import uuid
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.scraping_client import call

router = APIRouter(prefix="/admin/scraping", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
MAX_UPLOAD_BYTES = 5_000_000
JobId = Path(pattern=r"^[0-9a-f]{32}$")  # only ever a job id: nothing else can be spliced into the service's address


class JobIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    keywords: list[str] = Field(default_factory=list, max_length=10_000)
    urls: list[str] = Field(default_factory=list, max_length=10_000)
    target: dict[str, Any]
    options: dict[str, Any] = Field(default_factory=dict)


def _hosts(target: dict, urls: list[str]) -> list[str]:
    template = str(target.get("url_template") or "").replace("{keyword}", "x")
    return sorted({h for h in (urlsplit(u).hostname for u in [template, *urls[:1000]] if u) if h})[:20]


def _provider(target: Any) -> str | None:
    """The paid source a job reads through (Walmart or Target, via Apify: money is spent), for the audit log; None for a job the service fetches itself."""
    return target.get("source") if isinstance(target, dict) else None


async def _audit(db: AsyncSession, user: CurrentUser, action: str, job: dict, **details) -> None:
    await write_audit_log(db, user.user_id, action=action, entity_type="scraping_job", entity_id=uuid.UUID(job["id"]),
                          details={"name": job.get("name"), "items": job.get("total"), **details})
    await db.commit()


@router.get("/status")
async def status(current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES))) -> dict:
    """Whether the service answers, how many items are waiting or running, and how its proxies are doing (never their credentials)."""
    health = (await call("GET", "/health")).json()
    proxies = (await call("GET", "/v1/proxies")).json()
    return {"reachable": True, "queued": health["queued"], "running": health["running"], "proxies": proxies}


@router.post("/jobs", status_code=202)
async def create_job(
    payload: JobIn,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    job = (await call("POST", "/v1/jobs", json=payload.model_dump(exclude_none=True))).json()
    await _audit(db, current_user, "scraping.job.create", job, hosts=_hosts(payload.target, payload.urls), source="keywords", provider=_provider(payload.target))
    return job


@router.post("/jobs/upload", status_code=202)
async def upload_job(
    file: UploadFile = File(...),
    spec: str = Form(...),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"The file is larger than {MAX_UPLOAD_BYTES // 1_000_000} MB.")
    job = (await call("POST", "/v1/jobs/upload", files={"file": (file.filename or "upload.txt", content, file.content_type or "text/plain")},
                      data={"spec": spec})).json()
    try:
        provider = _provider(json.loads(spec).get("target"))
    except (ValueError, AttributeError):  # the service has already judged the spec; here it only decides what the audit says
        provider = None
    await _audit(db, current_user, "scraping.job.create", job, source="file", file=(file.filename or "")[:120], provider=provider)
    return job


@router.get("/jobs")
async def list_jobs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
) -> list[dict]:
    return (await call("GET", "/v1/jobs", params={"limit": limit, "offset": offset})).json()


@router.get("/jobs/{job_id}")
async def get_job(job_id: str = JobId, current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES))) -> dict:
    return (await call("GET", f"/v1/jobs/{job_id}")).json()


@router.get("/jobs/{job_id}/results")
async def results(
    job_id: str = JobId,
    format: str = Query("json", pattern="^(json|csv)$"),
    limit: int = Query(1000, ge=1, le=10_000),
    offset: int = Query(0, ge=0),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
):
    response = await call("GET", f"/v1/jobs/{job_id}/results", params={"format": format, "limit": limit, "offset": offset})
    if format == "csv":
        return Response(content=response.content, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="scrape-{job_id[:8]}.csv"'})
    return response.json()


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: str = JobId,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    job = (await call("POST", f"/v1/jobs/{job_id}/cancel")).json()
    await _audit(db, current_user, "scraping.job.cancel", job)
    return job


@router.delete("/jobs/{job_id}", status_code=204)
async def delete_job(
    job_id: str = JobId,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> None:
    job = (await call("GET", f"/v1/jobs/{job_id}")).json()
    await call("DELETE", f"/v1/jobs/{job_id}")
    await _audit(db, current_user, "scraping.job.delete", job)
