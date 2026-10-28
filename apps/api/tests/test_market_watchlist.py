"""Industries -> market ideas: a client who picks several industries is scored
against the products that belong in them, not only against their catalogue, so
a gym-equipment client sees a creatine trend. The ideas are hidden (not
catalogue) and never leak into the product list, counts or coverage."""

import uuid

import pytest
from fastapi import Response
from pydantic import ValidationError

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.market_ideas import INDUSTRIES, INDUSTRY_IDEAS
from app.market_watchlist import WATCH_SOURCE, WATCH_STATUS, sync_watchlist
from app.llm import CATEGORY_TAXONOMY
from app.routers import organizations, products, trends
from app.tasks import mapping, relevance


_DIMS: dict[str, int] = {}


def _one_hot(text: str) -> list[float]:
    """Every distinct text gets its own dimension, so unrelated texts have cosine 0."""
    v = [0.0] * 384
    v[_DIMS.setdefault(text, len(_DIMS))] = 1.0
    return v


class FakeEmbeddings:
    async def embed_document(self, text):
        return _one_hot(text)


@pytest.fixture(autouse=True)
def _fake_embeddings(monkeypatch):
    from app import market_watchlist

    monkeypatch.setattr(market_watchlist, "get_embedding_client", lambda: FakeEmbeddings())


def _vec(v: list[float]) -> str:
    return "[" + ",".join(str(x) for x in v) + "]"


def test_an_india_server_lists_indian_ideas_for_the_owners_categories(monkeypatch):
    import importlib

    from app import market_ideas
    from app.config import settings

    try:
        monkeypatch.setattr(settings, "market", "IN")
        india = importlib.reload(market_ideas)
        names = [n for n, _, _ in india.INDUSTRY_IDEAS["Apparel & Footwear"]]
        assert names[:2] == ["Kurtis and kurta sets", "Sarees"] and india.search_query("Kurtis and kurta sets") == "kurti for women"
        assert india.INDUSTRY_IDEAS["Pet Supplies"] == india.INDIA_INDUSTRY_IDEAS.get("Pet Supplies", india.INDUSTRY_IDEAS["Pet Supplies"])  # others unchanged
        for industry in india.INDIA_INDUSTRY_IDEAS:
            assert {c for _, c, _ in india.INDUSTRY_IDEAS[industry]} <= set(CATEGORY_TAXONOMY), industry
        assert india.INDUSTRIES == list(india.INDUSTRY_IDEAS)  # the same industry names as the US: the onboarding page is shared
    finally:
        monkeypatch.setattr(settings, "market", "US")
        importlib.reload(market_ideas)


def test_every_industry_has_ideas_in_a_known_category():
    assert "Fitness & Gym Equipment" in INDUSTRIES and "Pet Supplies" in INDUSTRIES
    for industry, ideas in INDUSTRY_IDEAS.items():
        assert len(ideas) >= 5, industry
        assert len({name for name, _, _ in ideas}) == len(ideas), f"duplicate idea in {industry}"
        assert {category for _, category, _ in ideas} <= set(CATEGORY_TAXONOMY), industry
    gym = {name for name, _, _ in INDUSTRY_IDEAS["Fitness & Gym Equipment"]}
    assert {"Protein powder", "Creatine powder"} <= gym


async def _ideas(admin_conn, org_id):
    return {r["name"]: r for r in await admin_conn.fetch(
        "SELECT name, status, source, category, description_embedding IS NOT NULL AS embedded "
        "FROM products WHERE organization_id = $1", org_id)}


async def test_picking_industries_adds_their_ideas_and_changing_them_swaps_the_list(admin_conn, make_org):
    org_id = await make_org()
    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")

    async def save(industries):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await organizations.update_my_organization(
                organizations.OrganizationUpdateRequest(industries=industries), user, db)

    org = await save(["Fitness & Gym Equipment", "Pet Supplies", "Pet Supplies"])  # duplicates collapse
    assert org.industries == ["Fitness & Gym Equipment", "Pet Supplies"] and org.industry == "Fitness & Gym Equipment"
    ideas = await _ideas(admin_conn, org_id)
    assert len(ideas) == len(INDUSTRY_IDEAS["Fitness & Gym Equipment"]) + len(INDUSTRY_IDEAS["Pet Supplies"])
    assert ideas["Creatine powder"]["status"] == WATCH_STATUS and ideas["Creatine powder"]["source"] == WATCH_SOURCE
    assert ideas["Creatine powder"]["embedded"] and ideas["Orthopedic dog bed"]["category"] == "pet_supplies"

    await save(["Fitness & Gym Equipment", "Pet Supplies"])  # saving again changes nothing
    assert len(await _ideas(admin_conn, org_id)) == len(ideas)

    await save(["Pet Supplies"])
    assert set(await _ideas(admin_conn, org_id)) == {n for n, _, _ in INDUSTRY_IDEAS["Pet Supplies"]}

    # one industry of the client's own is kept (it has no curated ideas), trimmed and de-duplicated
    assert organizations.OrganizationUpdateRequest(industries=["Pet Supplies", " Musical instruments ", "pet supplies"]).industries == [
        "Pet Supplies", "Musical instruments"]
    for bad in ([], ["  "], ["Pet Supplies", "Nope", "Also nope"], ["Other"], ["x"], ["a" * 81], ["Bad\x00name"]):
        with pytest.raises(ValidationError):
            organizations.OrganizationUpdateRequest(industries=bad)
    await save(["Pet Supplies", "Musical instruments"])  # the custom one adds no ideas and breaks nothing
    assert set(await _ideas(admin_conn, org_id)) == {n for n, _, _ in INDUSTRY_IDEAS["Pet Supplies"]}


async def test_ideas_are_not_catalogue(admin_conn, make_org):
    org_id = await make_org()
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Real SKU', 'manual', 'active')", org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await sync_watchlist(db, org_id, ["Fitness & Gym Equipment"])
        await db.commit()
    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        response = Response()
        listed = await products.list_products(response, 500, 0, user, db)
    assert [p.name for p in listed] == ["Real SKU"] and response.headers["X-Total-Count"] == "1"


async def test_a_creatine_trend_matches_the_gym_clients_creatine_idea_and_is_labelled(admin_conn, make_org, make_trend, monkeypatch):
    org_id = await make_org()
    creatine = next(d for n, _, d in INDUSTRY_IDEAS["Fitness & Gym Equipment"] if n == "Creatine powder")
    trend_id = await make_trend("Creatine gummies craze", category=["fitness_wellness"], status="validated")
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(_one_hot(creatine)), trend_id)

    async def no_llm(*_a, **_k):
        raise RuntimeError("no LLM in tests")

    class NoLLM:
        extract_attributes = staticmethod(no_llm)

    monkeypatch.setattr(mapping, "get_llm_client", lambda: NoLLM())
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await sync_watchlist(db, org_id, ["Fitness & Gym Equipment"])  # the client has NO catalogue at all
        await db.commit()
    await mapping._map_products_for_org(str(org_id))

    rows = await admin_conn.fetch(
        "SELECT p.name, m.match_score FROM trend_product_mapping m JOIN products p ON p.id = m.product_id "
        "WHERE m.trend_id = $1 AND m.organization_id = $2", trend_id, org_id)
    assert [r["name"] for r in rows] == ["Creatine powder"]  # only the idea that means the same thing

    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        detail = await trends.get_trend(trend_id, user, db)
    assert [(m.product_name, m.in_catalogue) for m in detail.mapped_products] == [("Creatine powder", False)]


async def test_market_ideas_do_not_widen_category_coverage(admin_conn, make_org, make_trend):
    org_id = await make_org()
    trend_id = await make_trend("Creatine")
    home = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, category) VALUES ($1, 'Kettle', 'manual', 'active', 'home') RETURNING id", org_id)
    idea = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, category) VALUES ($1, 'Creatine powder', 'industry_watch', 'watchlist', 'fitness_wellness') RETURNING id", org_id)
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
        "VALUES ($1, $2, $3, 0.7, 0.7, 0, 1)", trend_id, idea, org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        trend = await db.get(relevance.Trend, trend_id)
        # the trend touches only a market idea's category, which isn't one of the client's own
        assert await relevance._category_coverage_input(db, trend, org_id, {"home"}) == 0.0
    await admin_conn.execute("DELETE FROM trend_product_mapping WHERE product_id = $1", idea)
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
        "VALUES ($1, $2, $3, 0.7, 0.7, 0, 1)", trend_id, home, org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        trend = await db.get(relevance.Trend, trend_id)
        assert await relevance._category_coverage_input(db, trend, org_id, {"home"}) == 1.0
