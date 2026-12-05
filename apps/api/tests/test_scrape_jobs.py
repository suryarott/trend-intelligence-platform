"""On-demand scrape jobs (migration 0110, app/scrape_jobs.py): a new product queues a live read of its phrase on its market, unless
the phrase was read in the last 12 hours, one is already running or the client's daily cap is reached; a catalog upload queues its
first products only; GET /products/{id}/live-data shows collecting, then the stored results. US and India."""

import uuid
from datetime import date

import httpx
import pytest

from app import scrape_jobs
from app.auth.session import issue_app_token
from app.config import settings
from app.routers import products as products_router
from app.tasks import catalog as catalog_task


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """No LLM calls and no Celery broker in tests: a product's phrase is its name."""

    class _NoLLM:
        async def extract_attributes(self, text):
            raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: _NoLLM())
    monkeypatch.setattr(products_router, "get_llm_client", lambda: _NoLLM())
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)
    monkeypatch.setattr(products_router, "_trigger_client_graph_rebuild", lambda org: None)
    monkeypatch.setattr(settings, "scraper_jobs_url", "https://scraper.test/api/jobs")
    monkeypatch.setattr(settings, "scraper_jobs_secret", "test-secret")


@pytest.fixture
async def snapshots(admin_conn):
    """Adds marketplace search results for a phrase; deletes them afterwards."""
    phrases = []

    async def _add(phrase, country, captured_at="now()", marketplace="amazon", rank=1):
        phrases.append(phrase)
        await admin_conn.execute(
            f"""INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title,
                price, currency, url, source, captured_at)
                VALUES ($1, $2, ({captured_at})::date, 'search', $3::text, $4, $5, 'A ' || $3::text, 19.99, 'USD', 'https://example.org/p', 'scraper',
                {captured_at})""",
            marketplace, country, phrase, rank, f"P{rank}")

    yield _add
    for phrase in phrases:
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = $1", phrase)


async def _client_headers(admin_conn, org):
    user = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_manager'), $2) RETURNING id",
        org, f"{uuid.uuid4()}@example.com")
    return {"Authorization": f"Bearer {issue_app_token(user, org, 'client_manager')}"}


def _phrase():
    return f"dog bed {uuid.uuid4().hex[:8]}"


@pytest.mark.parametrize("market", ["US", "IN"])
async def test_a_new_product_queues_a_live_read_and_its_page_shows_collecting_then_the_results(
        admin_conn, make_org, asgi_app, snapshots, monkeypatch, market):
    monkeypatch.setattr(settings, "market", market)
    org, phrase = await make_org(), _phrase()
    headers = await _client_headers(admin_conn, org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        pid = (await client.post("/products", json={"name": phrase}, headers=headers)).json()["id"]
        jobs = await admin_conn.fetch("SELECT market, phrase, status FROM scrape_jobs WHERE organization_id = $1", org)
        assert [tuple(j) for j in jobs] == [(market, phrase, "queued")]
        live = (await client.get(f"/products/{pid}/live-data", headers=headers)).json()
        assert (live["status"], live["market"], live["listings"]) == ("collecting", market, [])

        await snapshots(phrase, market, rank=2)
        await snapshots(phrase, market, marketplace="flipkart" if market == "IN" else "walmart", rank=1)
        await admin_conn.execute("UPDATE scrape_jobs SET status = 'done' WHERE organization_id = $1", org)
        live = (await client.get(f"/products/{pid}/live-data", headers=headers)).json()
        assert live["status"] == "ready" and live["job_status"] == "done" and live["captured_on"] == date.today().isoformat()
        assert [(r["marketplace"], r["rank"]) for r in live["listings"]] == [
            ("amazon", 2), ("flipkart" if market == "IN" else "walmart", 1)]


async def test_no_job_when_the_phrase_was_read_in_the_last_12_hours_or_one_is_running(admin_conn, make_org, asgi_app, snapshots):
    org, fresh, old = await make_org(), _phrase(), _phrase()
    await snapshots(fresh, scrape_jobs.market())
    await snapshots(old, scrape_jobs.market(), captured_at="now() - interval '13 hours'")
    headers = await _client_headers(admin_conn, org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        pid = (await client.post("/products", json={"name": fresh}, headers=headers)).json()["id"]
        assert (await client.get(f"/products/{pid}/live-data", headers=headers)).json()["status"] == "ready"  # shown at once
        for _ in range(2):  # the second product with the same phrase finds the first one's job running
            await client.post("/products", json={"name": old}, headers=headers)
    assert [r["phrase"] for r in await admin_conn.fetch("SELECT phrase FROM scrape_jobs WHERE organization_id = $1", org)] == [old]


async def test_a_client_starts_at_most_the_daily_cap(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "scrape_jobs_per_org_per_day", 1)
    org = await make_org()
    headers = await _client_headers(admin_conn, org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        for _ in range(2):
            assert (await client.post("/products", json={"name": _phrase()}, headers=headers)).status_code == 201
    assert await admin_conn.fetchval("SELECT count(*) FROM scrape_jobs WHERE organization_id = $1", org) == 1


async def test_a_catalog_upload_queues_its_first_products_only(admin_conn, make_org, monkeypatch):
    monkeypatch.setattr(scrape_jobs, "CATALOG_LIVE_PRODUCTS", 2)
    org = await make_org()
    names = [_phrase() for _ in range(3)]
    upload_id = await admin_conn.fetchval(
        "INSERT INTO catalog_uploads (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org)
    await catalog_task._parse_catalog_csv(str(upload_id), str(org), "name\n" + "\n".join(names) + "\n")
    assert await admin_conn.fetchval("SELECT success_count FROM catalog_uploads WHERE id = $1", upload_id) == 3
    queued = {r["phrase"] for r in await admin_conn.fetch("SELECT phrase FROM scrape_jobs WHERE organization_id = $1", org)}
    assert len(queued) == 2 and queued < set(names)


async def test_no_job_while_the_scraper_is_not_configured(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "scraper_jobs_secret", "")
    org = await make_org()
    headers = await _client_headers(admin_conn, org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.post("/products", json={"name": _phrase()}, headers=headers)).status_code == 201
    assert await admin_conn.fetchval("SELECT count(*) FROM scrape_jobs WHERE organization_id = $1", org) == 0


def test_a_misconfigured_market_fails_loudly(monkeypatch):
    monkeypatch.setattr(settings, "market", "UK")
    with pytest.raises(ValueError, match="MARKET"):
        scrape_jobs.market()
