"""Moving on-demand scrape jobs through the product scraper (app/tasks/scrape_jobs.py, app/connectors/scraper_jobs.py): a queued job
is posted signed, a sent one is loaded by the ingestion engine once the scraper published it, and every way it can go wrong ends in
`failed` or a retry, never a job that collects forever. The scraper is an httpx mock; the ingestion engine's load is faked."""

import json

import httpx
import pytest

from app.config import settings
from app.connectors import scraper_jobs as api
from app.tasks import scrape_jobs as task

URL = "https://scraper.test/api/jobs"
SECRET = "test-secret"


@pytest.fixture(autouse=True)
def scraper_configured(monkeypatch):
    monkeypatch.setattr(settings, "scraper_jobs_url", URL)
    monkeypatch.setattr(settings, "scraper_jobs_secret", SECRET)


class Scraper:
    """The job API's answers: post_code for POST, remote[job_id] for GET (missing: 404). Checks every signature."""

    def __init__(self, post_code=202):
        self.post_code, self.remote, self.posted = post_code, {}, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        message = request.content.decode() if request.method == "POST" else request.url.path
        assert request.headers["X-Signature"] == api.signature(SECRET, request.headers["X-Timestamp"], message)
        if request.method == "POST":
            self.posted.append(json.loads(request.content))
            return httpx.Response(self.post_code, json={"status": "queued"})
        job_id = request.url.path.rsplit("/", 1)[1]
        if job_id not in self.remote:
            return httpx.Response(404, json={"error": "no such job"})
        return httpx.Response(200, json={"job_id": job_id, "status": self.remote[job_id], "error": "blocked" if self.remote[job_id] == "failed" else None})


@pytest.fixture
async def job(admin_conn, make_org):
    """A queued job of a fresh organisation; returns (org, job id) and reads its row back with .row()."""
    org = await make_org()
    product = await admin_conn.fetchval("INSERT INTO products (organization_id, name) VALUES ($1, 'Dog Bed') RETURNING id", org)

    async def _make(market="IN", age_minutes=0):
        return await admin_conn.fetchval(
            "INSERT INTO scrape_jobs (organization_id, product_id, market, phrase, created_at) "
            "VALUES ($1, $2, $3, 'dog bed', now() - make_interval(mins => $4)) RETURNING id", org, product, market, age_minutes)
    return org, _make


async def _row(admin_conn, job_id):
    return await admin_conn.fetchrow("SELECT status, error, sent_at, finished_at FROM scrape_jobs WHERE id = $1", job_id)


async def _advance(scraper, org):
    async with httpx.AsyncClient(transport=httpx.MockTransport(scraper)) as client:
        return await task.advance_org(client, org)


async def test_a_job_is_posted_then_loaded_once_the_scraper_published_it(admin_conn, job, monkeypatch):
    org, make = job
    job_id = await make(market="IN")
    loads = []

    async def fake_load(jid):
        loads.append(jid)
        return {"status": "not_complete"} if len(loads) == 1 else {"status": "ok", "snapshots": 12}
    monkeypatch.setattr(task, "load", fake_load)
    scraper = Scraper()

    assert await _advance(scraper, org) == {"sent": 1}
    assert scraper.posted == [{"job_id": str(job_id), "market": "in", "phrase": "dog bed"}]  # nothing about the client
    assert (await _row(admin_conn, job_id))["sent_at"] is not None

    scraper.remote[str(job_id)] = "running"
    assert await _advance(scraper, org) == {"sent": 1} and loads == []
    scraper.remote[str(job_id)] = "partial"
    assert await _advance(scraper, org) == {"sent": 1}  # _SUCCESS not visible yet: wait
    assert await _advance(scraper, org) == {"done": 1} and loads == [str(job_id)] * 2
    assert (await _row(admin_conn, job_id))["finished_at"] is not None
    assert await _advance(scraper, org) == {}  # nothing left to move


async def test_a_busy_scraper_is_asked_again_and_a_refusal_or_a_long_wait_fails_the_job(admin_conn, job):
    org, make = job
    fresh, old = await make(), await make(age_minutes=11)
    assert await _advance(Scraper(post_code=429), org) == {"queued": 1, "failed": 1}
    assert ((await _row(admin_conn, fresh))["status"], (await _row(admin_conn, old))["status"]) == ("queued", "failed")
    assert await _advance(Scraper(post_code=401), org) == {"failed": 1}
    assert "401" in (await _row(admin_conn, fresh))["error"]


async def test_a_job_the_scraper_failed_or_lost_or_left_too_long_fails(admin_conn, job, monkeypatch):
    org, make = job
    failed, lost, slow = await make(), await make(), await make()
    await admin_conn.execute("UPDATE scrape_jobs SET status = 'sent', sent_at = now() WHERE id = ANY($1::uuid[])", [failed, lost])
    await admin_conn.execute("UPDATE scrape_jobs SET status = 'sent', sent_at = now() - interval '31 minutes' WHERE id = $1", slow)
    scraper = Scraper()
    scraper.remote.update({str(failed): "failed", str(slow): "running"})
    assert await _advance(scraper, org) == {"failed": 3}
    errors = {k: (await _row(admin_conn, v))["error"] for k, v in (("failed", failed), ("lost", lost), ("slow", slow))}
    assert "blocked" in errors["failed"] and "no such job" in errors["lost"] and "30 minutes" in errors["slow"]


async def test_the_task_does_nothing_without_the_scraper_settings(monkeypatch):
    monkeypatch.setattr(settings, "scraper_jobs_url", "")
    assert "skipped" in await task.advance_all()
