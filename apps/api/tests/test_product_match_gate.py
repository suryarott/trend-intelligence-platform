"""A product matches a trend only when its description MEANS something close to the trend (settings.trend_product_min_semantic),
not merely when they share a category. Unrelated pairs already score ~0.59 on meaning, so the category credit alone used to be
enough: a generic fitness trend matched yoga mats, resistance bands and jump ropes."""

import math

import pytest

from app.config import settings
from app.tasks import mapping


def _vec(cosine_to_trend: float) -> str:
    """A unit vector at the given cosine to the trend's centroid, which points along dimension 0."""
    v = [0.0] * 384
    v[0], v[1] = cosine_to_trend, math.sqrt(1 - cosine_to_trend**2)
    return "[" + ",".join(str(x) for x in v) + "]"


@pytest.fixture
def no_llm(monkeypatch):
    async def refuse(*_a, **_k):
        raise RuntimeError("no LLM in tests")

    class NoLLM:
        extract_attributes = staticmethod(refuse)

    monkeypatch.setattr(mapping, "get_llm_client", lambda: NoLLM())


async def _product(admin_conn, org_id, name, cosine, category="fitness_wellness"):
    return await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, category, description, description_embedding) "
        "VALUES ($1, $2, 'manual', 'active', $5, $3, $4::vector) RETURNING id",
        org_id, name, f"{name} for sale", _vec(cosine), category,
    )


async def test_a_product_in_the_same_category_but_far_in_meaning_is_not_matched(admin_conn, make_org, make_trend, no_llm):
    org_id = await make_org()
    trend_id = await make_trend("Creatine gummies craze", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1.0), trend_id)
    same = await _product(admin_conn, org_id, "Creatine gummies", 1.0)
    close = await _product(admin_conn, org_id, "Protein bars", 0.78)
    far = await _product(admin_conn, org_id, "Yoga mat", 0.60)  # category credit alone would put it over the 0.45 bar

    await mapping._map_products_for_org(str(org_id))

    matched = {r["product_id"] for r in await admin_conn.fetch(
        "SELECT product_id FROM trend_product_mapping WHERE trend_id = $1 AND organization_id = $2", trend_id, org_id)}
    assert matched == {same, close}
    assert far not in matched
    # the 0.60 product really would have cleared the composite bar without the floor
    assert 0.5 * 0.60 + 0.2 * 1.0 >= settings.trend_product_mapping_threshold


async def test_a_match_that_stops_being_close_enough_is_removed_on_the_next_run(admin_conn, make_org, make_trend, no_llm):
    org_id = await make_org()
    trend_id = await make_trend("Creatine gummies craze", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1.0), trend_id)
    product_id = await _product(admin_conn, org_id, "Yoga mat", 0.60)
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
        "VALUES ($1, $2, $3, 0.5, 0.6, 0, 1)", trend_id, product_id, org_id)

    await mapping._map_products_for_org(str(org_id))

    assert await admin_conn.fetchval("SELECT count(*) FROM trend_product_mapping WHERE product_id = $1", product_id) == 0


async def test_close_in_meaning_is_necessary_but_not_enough_on_its_own(admin_conn, make_org, make_trend, no_llm):
    """The old composite bar still applies: a product in another category needs more than the floor to clear it."""
    org_id = await make_org()
    trend_id = await make_trend("Creatine gummies craze", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1.0), trend_id)
    just_over_the_floor = await _product(admin_conn, org_id, "Kettle", 0.76, category="home")  # 0.5*0.76 + 0.2*0.3 = 0.44, under 0.45
    well_over = await _product(admin_conn, org_id, "Shaker bottle", 0.85, category="home")  # 0.425 + 0.06 = 0.485

    await mapping._map_products_for_org(str(org_id))

    matched = {r["product_id"] for r in await admin_conn.fetch(
        "SELECT product_id FROM trend_product_mapping WHERE trend_id = $1 AND organization_id = $2", trend_id, org_id)}
    assert matched == {well_over} and just_over_the_floor not in matched


async def _idea(admin_conn, org_id, name, cosine, category="fitness_wellness"):
    """A market idea: a hidden 'watchlist' product (app/market_watchlist.py)."""
    return await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, category, description, description_embedding, attributes) "
        "VALUES ($1, $2, 'industry_watch', 'watchlist', $5, $3, $4::vector, '{\"search_query\": []}'::jsonb) RETURNING id",
        org_id, name, f"{name} idea", _vec(cosine), category,
    )


async def _mapped(admin_conn, trend_id, org_id):
    return {r["product_id"] for r in await admin_conn.fetch(
        "SELECT product_id FROM trend_product_mapping WHERE trend_id = $1 AND organization_id = $2", trend_id, org_id)}


async def test_a_market_idea_the_client_already_sells_is_not_matched_and_its_old_match_goes(admin_conn, make_org, make_trend, no_llm):
    """Production 2026-10-13: "Insulated water bottle" (an idea) beside "Insulated Water Bottle" (a product) counted as a potential addition."""
    org_id = await make_org()
    trend_id = await make_trend("Insulated water bottles", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1.0), trend_id)
    sold = await _product(admin_conn, org_id, "Insulated Water Bottle", 0.95)
    duplicate = await _idea(admin_conn, org_id, "Insulated water bottle", 0.95)
    real_idea = await _idea(admin_conn, org_id, "Pickleball paddles", 0.9)
    await admin_conn.execute(  # matched in an earlier run, before the check existed
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
        "VALUES ($1, $2, $3, 0.8, 0.95, 0, 1)", trend_id, duplicate, org_id)

    await mapping._map_products_for_org(str(org_id))

    assert await _mapped(admin_conn, trend_id, org_id) == {sold, real_idea}  # the product and the genuinely new idea; not the duplicate


async def test_the_idea_comes_back_when_the_client_stops_selling_the_product(admin_conn, make_org, make_trend, no_llm):
    org_id = await make_org()
    trend_id = await make_trend("Insulated water bottles", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1.0), trend_id)
    sold = await _product(admin_conn, org_id, "Insulated Water Bottle", 0.95)
    idea = await _idea(admin_conn, org_id, "Insulated water bottle", 0.95)

    await mapping._map_products_for_org(str(org_id))
    assert await _mapped(admin_conn, trend_id, org_id) == {sold}

    await admin_conn.execute("DELETE FROM trend_product_mapping WHERE product_id = $1", sold)
    await admin_conn.execute("DELETE FROM products WHERE id = $1", sold)
    await mapping._map_products_for_org(str(org_id))
    assert await _mapped(admin_conn, trend_id, org_id) == {idea}


async def test_an_idea_that_is_only_close_to_a_product_is_still_matched(admin_conn, make_org, make_trend, no_llm):
    org_id = await make_org()
    trend_id = await make_trend("Camping stoves", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1.0), trend_id)
    await _product(admin_conn, org_id, "Camping tent", 0.5)
    idea = await _idea(admin_conn, org_id, "Portable camping stove", 0.95)  # shares "camping" with the tent: not the same product

    await mapping._map_products_for_org(str(org_id))

    assert idea in await _mapped(admin_conn, trend_id, org_id)
