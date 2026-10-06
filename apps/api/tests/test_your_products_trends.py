"""'Your products in the market' on the Relevant Trends screen: each of the client's own products with its Google
Trends reading (score, direction, momentum, a small curve). It makes the screen useful when no outside trend has
matched a product yet, which is the usual state for a new client."""

import json
import uuid
from datetime import date, timedelta

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import trends as trends_router


def series(values):
    start = date(2026, 4, 5)
    return [[(start + timedelta(weeks=i)).isoformat(), v] for i, v in enumerate(values)]


@pytest.fixture
async def world(admin_conn, make_org):
    keywords: list[str] = []

    async def product(org_id, name, keyword, status="active"):
        await admin_conn.execute(
            "INSERT INTO products (organization_id, name, sku, source, status, attributes) VALUES ($1, $2, $3, 'manual', $4, $5::jsonb)",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}", status, json.dumps({"search_query": [keyword]}))

    async def reading(keyword, status="ok", score=50.0, direction="steady", values=None, read_as=None):
        keywords.append(keyword)
        metrics = {"momentum_4w": 0.25, "momentum_12w": -0.1, "yoy": 0.4, "weeks": len(values or [])}
        if read_as:
            metrics["read_as"] = read_as
        await admin_conn.execute(
            "INSERT INTO keyword_market_trends (keyword, status, source, score, direction, metrics, series) VALUES ($1, $2, 'dataforseo', $3, $4, $5::jsonb, $6::jsonb)",
            keyword, status, score, direction, json.dumps(metrics), json.dumps(series(values or [])))

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "reading": staticmethod(reading)})
    for kw in keywords:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", kw)


async def call(org_id):
    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await trends_router.get_your_products_trends(user, db)


async def test_each_product_with_a_reading_is_listed_strongest_first_with_its_curve(world):
    org = await world.org()
    tag = uuid.uuid4().hex[:6]
    await world.product(org, "Kashmir Willow Cricket Bat", f"cricket bat {tag}")
    await world.product(org, "Carbon Badminton Racket", f"badminton racket {tag}")
    await world.product(org, "Mystery Gadget", f"no reading yet {tag}")  # no reading: left out
    await world.reading(f"cricket bat {tag}", score=71.4, direction="rising", values=list(range(10, 40)))
    await world.reading(f"badminton racket {tag}", score=38.0, direction="falling", values=[50, 48, 40])
    result = await call(org)
    assert [r.product_name for r in result] == ["Kashmir Willow Cricket Bat", "Carbon Badminton Racket"]
    top = result[0]
    assert (top.score, top.direction, top.keyword) == (71.4, "rising", f"cricket bat {tag}")
    assert (top.momentum_4w, top.momentum_12w, top.yoy) == (0.25, -0.1, 0.4)
    assert top.curve == list(range(14, 40))  # the last 26 weekly points, just the values
    assert result[1].curve == [50, 48, 40]


async def test_a_reading_of_a_broader_search_is_shown_and_labelled(world):
    org = await world.org()
    tag = uuid.uuid4().hex[:6]
    await world.product(org, "Kashmir Willow Cricket Bat", f"kashmir willow cricket bat {tag}")
    await world.reading(f"kashmir willow cricket bat {tag}", status="broader", score=55, values=[1, 2, 3], read_as="cricket bat")
    (item,) = await call(org)
    assert item.read_as == "cricket bat"


async def test_readings_with_no_data_and_market_ideas_are_not_listed(world):
    org = await world.org()
    tag = uuid.uuid4().hex[:6]
    await world.product(org, "Obscure Thing", f"obscure thing {tag}")
    await world.product(org, "Protein Powder (market idea)", f"protein powder {tag}", status="watchlist")
    await world.reading(f"obscure thing {tag}", status="no_data", score=None)
    await world.reading(f"protein powder {tag}", score=60, values=[5, 6])
    assert await call(org) == []


async def test_one_client_never_sees_another_clients_products(world):
    org_a, org_b = await world.org(), await world.org()
    tag = uuid.uuid4().hex[:6]
    await world.product(org_a, "A's Bat", f"cricket bat {tag}")
    await world.reading(f"cricket bat {tag}", score=60, values=[1, 2])
    assert [r.product_name for r in await call(org_a)] == ["A's Bat"]
    assert await call(org_b) == []  # the reading is shared, the product list is not
