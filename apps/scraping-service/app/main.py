"""The scraping service API (docs: apps/scraping-service/README.md).

POST /v1/jobs           keywords and/or addresses in JSON, plus what to fetch and which selectors to keep
POST /v1/jobs/upload    the same with the keywords and addresses in a .txt, .csv, .json or .jsonl file (multipart: file + spec)
GET  /v1/jobs, /v1/jobs/{id}, /v1/jobs/{id}/results (json or csv), POST /v1/jobs/{id}/cancel, DELETE /v1/jobs/{id}
GET  /v1/proxies        the pool's health, without credentials
GET  /health            no token needed
Every /v1 route needs "Authorization: Bearer <SCRAPING_API_TOKEN>". The service is for apps/api to call, not for the internet.
"""

from __future__ import annotations

import asyncio
import csv
import hmac
import io
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.config import settings
from app.fetcher import Fetcher
from app.files import BadFile, parse_upload
from app.proxies import BadProxy, ProxyPool, parse_proxy_list
from app.safety import UnsafeTarget, check_syntax
from app.schemas import JobCreate, JobOut, Options, ResultsOut, Target, UploadSpec
from app.store import Store
from app.worker import Worker

logger = logging.getLogger(__name__)
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def load_pool() -> ProxyPool:
    text = settings.proxies
    if settings.proxy_file:
        with open(settings.proxy_file, encoding="utf-8") as handle:
            text += "\n" + handle.read()
    return ProxyPool(parse_proxy_list(text), settings.proxy_strategy, settings.blocked_cooldown_seconds, settings.proxy_fail_cooldown_seconds)


def require_token(authorization: str | None = Header(default=None)) -> None:
    if not settings.api_token:
        raise HTTPException(503, "SCRAPING_API_TOKEN is not set on the service")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), settings.api_token.encode()):
        raise HTTPException(401, "missing or wrong token")


def _iso(value: float | None) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(value, tz=timezone.utc)


def _out(job: dict) -> JobOut:
    return JobOut(**{**job, "created_at": _iso(job["created_at"]), "started_at": _iso(job["started_at"]), "finished_at": _iso(job["finished_at"])})


def _check_target(target: Target, options: Options, keywords: list[str], urls: list[str]) -> None:
    """Everything about a job that can be refused before it is queued; raises HTTPException(422)."""
    from scrapling.core.translator import css_to_xpath

    problems: list[str] = []
    if len(keywords) + len(urls) > settings.max_items_per_job:
        problems.append(f"a job takes at most {settings.max_items_per_job} keywords and addresses")
    if target.source:  # read through Apify: no proxy, no selectors, but it costs money
        if not settings.apify_token:
            problems.append(f"{target.source} is read through Apify, which is not set up on this service (SCRAPING_APIFY_TOKEN is empty)")
        if len(keywords) + len(urls) > settings.apify_max_items_per_job:
            problems.append(f"a paid job takes at most {settings.apify_max_items_per_job} keywords and addresses")
    elif settings.require_proxy and not options.use_proxy:
        problems.append("this service does not allow requests without a proxy")
    for css in [c for c, _ in target.fields().values()] + ([target.row_selector] if target.row_selector else []):
        try:
            css_to_xpath(css)
        except Exception:  # noqa: BLE001
            problems.append(f"not a valid CSS selector: {css[:80]}")
    probes = ([target.url_template.replace("{keyword}", "x")] if keywords and target.url_template else []) + urls[:1000]
    for url in probes:
        try:
            check_syntax(url)
        except UnsafeTarget as exc:
            problems.append(f"{url[:100]}: {exc}")
            break
    if problems:
        raise HTTPException(422, "; ".join(problems))


def _csv_cell(value) -> str:
    text = ", ".join(map(str, value)) if isinstance(value, list) else "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_START) else text  # a spreadsheet must not run a scraped value as a formula


def create_app(*, store: Store | None = None, fetcher: Fetcher | None = None, run_worker: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = store or Store(settings.db_path)
        removed = app.state.store.purge_older_than(settings.result_ttl_days)
        if removed:
            logger.info("deleted %d finished jobs older than %d days", removed, settings.result_ttl_days)
        try:
            app.state.pool = fetcher.pool if fetcher else load_pool()
        except (BadProxy, OSError) as exc:
            raise RuntimeError(f"the proxy list could not be read: {exc}") from None
        app.state.fetcher = fetcher or Fetcher(app.state.pool)
        stop, task = asyncio.Event(), None
        if run_worker:
            task = asyncio.create_task(Worker(app.state.store, app.state.fetcher).run(stop, settings.workers))
        try:
            yield
        finally:
            stop.set()
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    app = FastAPI(title="Scraping service", lifespan=lifespan, docs_url="/docs" if settings.docs else None,
                  redoc_url=None, openapi_url="/openapi.json" if settings.docs else None)
    auth = [Depends(require_token)]

    @app.get("/health")
    async def health() -> dict:
        pool: ProxyPool = app.state.pool
        return {"status": "ok", **app.state.store.queue_depth(), "proxies": len(pool.proxies), "token_set": bool(settings.api_token)}

    @app.get("/v1/proxies", dependencies=auth)
    async def proxies() -> dict:
        return {**app.state.pool.status(), "require_proxy": settings.require_proxy, "strategy": settings.proxy_strategy}

    @app.post("/v1/jobs", response_model=JobOut, status_code=202, dependencies=auth)
    async def create_job(payload: JobCreate) -> JobOut:
        keywords = list(dict.fromkeys(k.strip() for k in payload.keywords if k.strip()))
        urls = list(dict.fromkeys(u.strip() for u in payload.urls if u.strip()))
        if any(len(k) > 200 for k in keywords) or any(len(u) > 2000 for u in urls):
            raise HTTPException(422, "a keyword is at most 200 characters and an address 2000")
        _check_target(payload.target, payload.options, keywords, urls)
        return await _queue(payload.name, payload.target, payload.options, keywords, urls, skipped=0)

    @app.post("/v1/jobs/upload", response_model=JobOut, status_code=202, dependencies=auth)
    async def upload_job(file: UploadFile = File(...), spec: str = Form(...)) -> JobOut:
        content = await file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, f"the file is larger than {settings.max_upload_bytes} bytes")
        try:
            parsed_spec = UploadSpec.model_validate(json.loads(spec))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(422, f"spec: {str(exc)[:300]}") from None
        try:
            parsed = parse_upload(file.filename or "", content, settings.max_items_per_job)
        except BadFile as exc:
            raise HTTPException(422, str(exc)) from None
        if parsed.keywords and not parsed_spec.target.source and not (parsed_spec.target.url_template and "{keyword}" in parsed_spec.target.url_template):
            raise HTTPException(422, "the file has keywords, so spec.target.url_template must contain {keyword}")
        _check_target(parsed_spec.target, parsed_spec.options, parsed.keywords, parsed.urls)
        return await _queue(parsed_spec.name or file.filename, parsed_spec.target, parsed_spec.options, parsed.keywords, parsed.urls, parsed.skipped)

    async def _queue(name, target: Target, options: Options, keywords: list[str], urls: list[str], skipped: int) -> JobOut:
        items = [{"keyword": k} for k in keywords] + [{"url": u} for u in urls]
        job_id = await asyncio.to_thread(
            app.state.store.create_job, name, {"target": target.model_dump(), "options": options.model_dump(), "skipped": skipped}, items)
        return _out(app.state.store.get_job(job_id))

    @app.get("/v1/jobs", response_model=list[JobOut], dependencies=auth)
    async def list_jobs(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)) -> list[JobOut]:
        return [_out(j) for j in app.state.store.list_jobs(limit, offset)]

    def _job(job_id: str) -> dict:
        job = app.state.store.get_job(job_id)
        if job is None:
            raise HTTPException(404, "no such job")
        return job

    @app.get("/v1/jobs/{job_id}", response_model=JobOut, dependencies=auth)
    async def get_job(job_id: str) -> JobOut:
        return _out(_job(job_id))

    @app.get("/v1/jobs/{job_id}/results", dependencies=auth)
    async def results(job_id: str, format: str = Query("json", pattern="^(json|csv)$"), limit: int = Query(1000, ge=1, le=10_000),
                      offset: int = Query(0, ge=0)):
        job = _job(job_id)
        items = app.state.store.results(job_id, limit, offset)
        if format == "json":
            return ResultsOut(job_id=job_id, total=job["total"], items=items)
        names: list[str] = []
        for item in items:
            for row in item["rows"]:
                names += [n for n in row if n not in names]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["keyword", "url", "status", "error", *names])
        for item in items:
            head = [_csv_cell(item["keyword"]), _csv_cell(item["url"]), item["status"], _csv_cell(item["error"])]
            for row in item["rows"] or [{}]:
                writer.writerow([*head, *(_csv_cell(row.get(n)) for n in names)])
        return StreamingResponse(iter([buffer.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="scrape-{job_id[:8]}.csv"'})

    @app.post("/v1/jobs/{job_id}/cancel", response_model=JobOut, dependencies=auth)
    async def cancel(job_id: str) -> JobOut:
        _job(job_id)
        app.state.store.cancel_job(job_id)
        return _out(_job(job_id))

    @app.delete("/v1/jobs/{job_id}", status_code=204, dependencies=auth)
    async def delete(job_id: str) -> None:
        job = _job(job_id)
        if job["status"] in ("queued", "running"):
            raise HTTPException(409, "cancel the job before deleting it")
        app.state.store.delete_job(job_id)

    return app


app = create_app()
