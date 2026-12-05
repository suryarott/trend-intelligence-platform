"""The product scraper's on-demand job API (product-scraper backend/jobs_api.py): post a job, read its status.

Every request carries X-Timestamp (unix seconds) and X-Signature, the hex HMAC-SHA256 of "<timestamp>.<body>" (a GET signs
"<timestamp>.<path>") with SCRAPER_JOBS_SECRET. Only the job id, market and phrase are sent.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlsplit

import httpx

from app.config import settings

TIMEOUT = 15.0


class ScraperBusy(RuntimeError):
    """The scraper could not take the request now (queue full, down, unreachable): try again on the next run."""


class ScraperRefused(RuntimeError):
    """The scraper refused the request (bad body or signature, API switched off): trying again will not help."""


def signature(secret: str, timestamp: str, message: str) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.{message}".encode(), hashlib.sha256).hexdigest()


def _headers(message: str) -> dict:
    ts = str(int(time.time()))
    return {"X-Timestamp": ts, "X-Signature": signature(settings.scraper_jobs_secret, ts, message), "Content-Type": "application/json"}


def _answer(response: httpx.Response) -> dict:
    """The JSON answer of a 2xx; ScraperBusy for 429 and 5xx, ScraperRefused for any other status."""
    if response.status_code == 429 or response.status_code >= 500:
        raise ScraperBusy(f"scraper answered {response.status_code}: {response.text[:200]}")
    if response.status_code >= 300:
        raise ScraperRefused(f"scraper answered {response.status_code}: {response.text[:200]}")
    return response.json()


async def post_job(client: httpx.AsyncClient, job_id: str, market: str, phrase: str) -> dict:
    """{job_id, status: queued | exists, s3_prefix}. Posting the same id again changes nothing on the scraper."""
    body = json.dumps({"job_id": job_id, "market": market.lower(), "phrase": phrase})
    try:
        response = await client.post(settings.scraper_jobs_url, content=body, headers=_headers(body), timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise ScraperBusy(f"scraper unreachable: {type(exc).__name__}: {exc}") from exc
    return _answer(response)


async def job_status(client: httpx.AsyncClient, job_id: str) -> dict | None:
    """{job_id, status: queued | running | done | partial | failed, rows, targets, error}, or None when the scraper has no such job."""
    url = f"{settings.scraper_jobs_url.rstrip('/')}/{job_id}"
    try:
        response = await client.get(url, headers=_headers(urlsplit(url).path), timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise ScraperBusy(f"scraper unreachable: {type(exc).__name__}: {exc}") from exc
    if response.status_code == 404:
        return None
    return _answer(response)
