"""DataForSEO Merchant API connector + enrichment workflow, against a
mocked API returning the response shapes seen in the 2026-09-27 live call."""

import itertools
import json

import httpx
import pytest

from app.config import settings
from app.connectors import dataforseo_merchant as merchant
from app.db import fresh_worker_session, set_tenant
from app.models import Product
from app.tasks import product_enrichment as enrich

SERP_ITEM = {
    "type": "google_shopping_serp", "title": "Hoka Ora Recovery Slide 3", "price": 60, "currency": "USD",
    "product_id": "9931267821889119592", "data_docid": "10446791719110016022", "gid": "8472237599561153886",
    "seller": "REI", "product_rating": {"type": "rating_element", "value": 4.3, "votes_count": 6500, "rating_max": 5},
    "product_images": ["https://encrypted-tbn2.gstatic.com/shopping?q=tbn:a"],
    "shopping_url": "https://google.com/search?ibp=oshop&q=x",
}
SEARCH_RESULT = {"keyword": "recovery slide", "items": [
    {"type": "google_shopping_paid", "title": "Ad", "url": "https://ads.example"},
    SERP_ITEM,
    {"type": "google_shopping_carousel", "items": [
        {**SERP_ITEM, "product_id": "111", "title": "OOFOS OOahh Slide", "seller": "Zappos", "product_images": []},
        {**SERP_ITEM},  # duplicate listing inside a carousel
    ]},
    {"type": "google_shopping_serp", "title": "No id"},
]}
INFO_RESULT = {"product_id": "9931267821889119592", "items": [{
    "type": "product_info_element", "product_id": "9931267821889119592", "title": "Hoka Ora Recovery Slide 3",
    "description": "Recover in true style &amp; comfort.",
    "images": ["https://encrypted-tbn0.gstatic.com/shopping?q=tbn:1", "javascript:alert(1)"],
    "features": None,
    "specifications": [
        {"type": "shopping_specification", "block_name": None, "specification_name": "Men&#39;s Size",
         "specification_value": "Size 9, Size 10"},
        {"type": "shopping_specification", "block_name": "General", "specification_name": "Material",
         "specification_value": "EVA"},
        {"type": "shopping_specification", "specification_name": "Empty", "specification_value": None},
        {"type": "shopping_specification", "specification_name": "Basketball Shoes", "specification_value": "No"},
    ],
    "sellers": [
        {"type": "product_seller", "title": "Zappos.com", "url": "https://www.zappos.com/p",
         "price": {"current": 59.95, "currency": "USD"}, "product_availability": "in_stock",
         "seller_rating": {"value": 4.845, "votes_count": 136, "rating_max": 5}},
        {"type": "product_seller", "title": "HOKA", "url": "https://www.hoka.com/p",
         "price": {"current": 60, "currency": "USD"}, "product_availability": "in_stock"},
    ],
    "rating": None,
}]}


def test_parse_candidates_skips_ads_dedupes_and_flattens_carousels():
    cands = merchant.parse_candidates(SEARCH_RESULT)
    assert [c["listing_id"] for c in cands] == ["9931267821889119592", "111"]
    top = cands[0]
    assert (top["title"], top["price"], top["seller"]) == ("Hoka Ora Recovery Slide 3", 60, "REI")
    assert top["rating"] == {"value": 4.3, "votes": 6500, "max": 5}
    assert top["image_url"].startswith("https://") and cands[1]["image_url"] is None


def test_parse_product_info_unescapes_and_summarizes_prices():
    d = merchant.parse_product_info(INFO_RESULT)
    assert d["description"] == "Recover in true style & comfort."
    assert d["specifications"] == [
        {"group": None, "name": "Men's Size", "value": "Size 9, Size 10"},
        {"group": "General", "name": "Material", "value": "EVA"},
    ]
    assert d["images"] == ["https://encrypted-tbn0.gstatic.com/shopping?q=tbn:1"]  # non-https dropped
    assert (d["price_min"], d["price_max"], d["currency"]) == (59.95, 60, "USD")
    assert [s["name"] for s in d["sellers"]] == ["Zappos.com", "HOKA"]


class FakeDataForSEO:
    def __init__(self):
        self.ids = itertools.count(1)
        self.posted = []  # (kind, payload)
        self.kind_of = {}
        self.pending_polls_left = 1  # first poll of each task says "in queue"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.headers["authorization"].startswith("Basic ")
        if path.endswith("/task_post"):
            kind = path.split("/merchant/google/")[1].split("/")[0]
            payload = json.loads(request.content)[0]
            self.posted.append((kind, payload))
            tid = f"t{next(self.ids)}"
            self.kind_of[tid] = kind
            return httpx.Response(200, json={"status_code": 20000, "tasks": [
                {"id": tid, "status_code": 20100, "status_message": "Task Created.", "cost": 0.002}]})
        tid = path.rsplit("/", 1)[1]
        if self.pending_polls_left:
            self.pending_polls_left -= 1
            return httpx.Response(200, json={"status_code": 20000, "tasks": [
                {"id": tid, "status_code": 40602, "status_message": "Task In Queue."}]})
        self.pending_polls_left = 1
        result = SEARCH_RESULT if self.kind_of[tid] == "products" else INFO_RESULT
        return httpx.Response(200, json={"status_code": 20000, "tasks": [
            {"id": tid, "status_code": 20000, "status_message": "Ok.", "result": [result]}]})


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_login", "test-login")
    monkeypatch.setattr(settings, "dataforseo_password", "test-password")
    fake = FakeDataForSEO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    return fake, merchant.MerchantAPI(client)


def test_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_login", "")
    with pytest.raises(merchant.MerchantNotConfiguredError):
        merchant.MerchantAPI()


async def _product(admin_conn, org_id, image_url=None):
    return await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, sku, source, image_url, attributes) "
        "VALUES ($1, 'Recovery Slide', 'RS-1', 'manual', $2, '{\"use_case\": [\"recovery\"]}') RETURNING id",
        org_id, image_url)


async def test_full_enrichment_flow(admin_conn, make_org, api):
    fake, client = api
    org_id = await make_org()
    product_id = await _product(admin_conn, org_id)
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            product = await db.get(Product, product_id)
            row = await enrich.start_enrichment(db, product, None, None, client)
            await db.commit()
            await set_tenant(db, org_id)  # SET LOCAL ends with each transaction
            assert fake.posted[0] == ("products", {"keyword": "Recovery Slide", "depth": 20, "location_code": 2840,
                                                   "language_code": "en", "priority": 2})
            assert await enrich.advance(db, row, client) == "searching"  # still queued
            assert await enrich.advance(db, row, client) == "candidates_ready"
            assert [c["listing_id"] for c in row.candidates] == ["9931267821889119592", "111"]

            with pytest.raises(ValueError):
                await enrich.select_listing(db, row, "not-offered", client)
            await enrich.select_listing(db, row, "9931267821889119592", client)
            assert fake.posted[1][0] == "product_info" and fake.posted[1][1]["product_id"] == "9931267821889119592"
            await enrich.advance(db, row, client)
            assert await enrich.advance(db, row, client) == "done"
            assert float(row.cost_usd) == pytest.approx(0.004)
            await db.commit()

        stored = await admin_conn.fetchrow("SELECT image_url, attributes FROM products WHERE id = $1", product_id)
        attrs = json.loads(stored["attributes"])
        assert stored["image_url"] == "https://encrypted-tbn0.gstatic.com/shopping?q=tbn:1"
        assert attrs["use_case"] == ["recovery"]  # existing attributes kept
        assert attrs["market"]["price_min"] == 59.95 and attrs["market"]["sellers_count"] == 2
        assert {"group": "General", "name": "Material", "value": "EVA"} in attrs["market"]["specifications"]
    finally:
        await admin_conn.execute("DELETE FROM product_enrichments WHERE organization_id = $1", org_id)


async def test_clients_own_photo_is_never_replaced(admin_conn, make_org):
    org_id = await make_org()
    product_id = await _product(admin_conn, org_id, image_url="https://cdn.client.example/own.jpg")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        product = await db.get(Product, product_id)
        enrich.apply_details(product, merchant.parse_product_info(INFO_RESULT))
        await db.commit()
    assert await admin_conn.fetchval("SELECT image_url FROM products WHERE id = $1", product_id) == \
        "https://cdn.client.example/own.jpg"


async def test_daily_limit(admin_conn, make_org, api, monkeypatch):
    _, client = api
    monkeypatch.setattr(settings, "dataforseo_merchant_enrichments_per_org_per_day", 1)
    org_id = await make_org()
    product_id = await _product(admin_conn, org_id)
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            product = await db.get(Product, product_id)
            await enrich.start_enrichment(db, product, "x", None, client)
            await db.commit()
            await set_tenant(db, org_id)
            with pytest.raises(enrich.EnrichmentLimitError):
                await enrich.start_enrichment(db, product, "x", None, client)
    finally:
        await admin_conn.execute("DELETE FROM product_enrichments WHERE organization_id = $1", org_id)
