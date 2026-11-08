"""Admin -> Market data (app/routers/admin_market_data.py, migration 0094): what is stored in marketplace_listing_snapshots, per marketplace,
country, source and day, for platform admins only. The manual CSV upload was removed on 2026-11-08: the product scraper's files in S3 feed
this table now, so there is no upload endpoint any more."""

import uuid
from datetime import date

import httpx
import pytest

from app.auth.session import issue_app_token


async def user(admin_conn, org, role):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
        org, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return {"Authorization": f"Bearer {issue_app_token(uid, org, role)}"}


@pytest.fixture
async def web(asgi_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        yield client


@pytest.fixture
async def stored(admin_conn):
    today = date.today()
    for i, query in enumerate(["kurti", "kurti", "saree"]):
        await admin_conn.execute(
            "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency, url, source) "
            "VALUES ('zzajio', 'IN', $1, 'search', $2, $3, $4, 'A kurti', 499, 'INR', 'https://www.ajio.com/p/x', 'scraper')", today, query, i + 1, f"p{i}")
    yield today
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE marketplace LIKE 'zz%'")


async def test_platform_admins_see_what_is_stored_per_marketplace_source_and_day(web, admin_conn, make_org, stored):
    headers = await user(admin_conn, await make_org(), "platform_admin")
    summary = [s for s in (await web.get("/admin/market-data", headers=headers)).json() if s["marketplace"] == "zzajio"]
    assert summary == [{"marketplace": "zzajio", "country": "IN", "source": "scraper", "captured_on": stored.isoformat(), "queries": 2, "rows": 3}]


async def test_clients_cannot_read_it_and_the_upload_is_gone(web, admin_conn, make_org):
    client = await user(admin_conn, await make_org(), "client_admin")
    assert (await web.get("/admin/market-data", headers=client)).status_code == 403
    admin = await user(admin_conn, await make_org(), "platform_admin")
    assert (await web.post("/admin/market-data/listings", headers=admin, files={"file": ("x.csv", b"a", "text/csv")})).status_code in (404, 405)
    assert (await web.get("/admin/market-data/template.csv", headers=admin)).status_code in (404, 405)
