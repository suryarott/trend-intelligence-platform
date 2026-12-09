"""Competitor stores approved by themselves (app/tasks/store_discovery.py): only a Shopify store with products that robots.txt lets the
scraper read, whose shop name is the seller's; a client's pending competitor first; marketplaces, rejected stores and rate limits are
never approved. The stores' sites are faked with httpx.MockTransport."""

import json

import httpx
import pytest

from app.config import settings
from app.tasks import store_discovery as sd

SHOPS = {  # domain -> (products.json status, robots.txt, meta.json name)
    "zqgoods.com": (200, "User-agent: *\nDisallow: /checkout", "ZQ Goods"),
    "zqclient.com": (200, "", "Client Rival"),
    "zqnorobots.com": (200, "User-agent: *\nDisallow: /products.json", "Zqnorobots"),
    "zqother.com": (200, "", "Somebody Else"),
}


def fake_sites(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "zqbusy.com":
        return httpx.Response(429, text="local_rate_limited")
    if host.removeprefix("www.") not in SHOPS:
        return httpx.Response(404, text="Not found")
    status, robots, name = SHOPS[host.removeprefix("www.")]
    if path == "/products.json":
        return httpx.Response(status, json={"products": [{"id": 1, "title": "A thing"}]})
    if path == "/robots.txt":
        return httpx.Response(200, text=robots)
    if path == "/meta.json":
        return httpx.Response(200, json={"name": name})
    return httpx.Response(404)


@pytest.fixture
def sites(monkeypatch):
    async def public(_url):
        return None

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(sd, "webhook_url_problem", public)
    monkeypatch.setattr(sd.asyncio, "sleep", no_wait)
    return httpx.AsyncClient(transport=httpx.MockTransport(fake_sites))


def test_a_seller_name_becomes_the_domains_it_may_be():
    assert sd.domain_guesses("palmonas.com", "IN") == ["palmonas.com"]
    assert sd.domain_guesses("Rogue Fitness", "US") == ["roguefitness.com"]
    assert sd.domain_guesses("ZARA India", "IN") == ["zara.in", "zara.com", "zara.co.in"]
    assert sd.domain_guesses("Walmart - Seller", "US") == ["walmart.com"]
    assert sd.names_match("Anker US", "Anker") and not sd.names_match("Anker", "Somebody Else")


@pytest.mark.parametrize("domain,seller,ok,why", [
    ("zqgoods.com", "ZQ Goods", True, "Shopify"),
    ("zqmart.com", "Zqmart", False, "not a Shopify store"),
    ("zqnorobots.com", None, False, "robots.txt"),
    ("zqother.com", "Zqother", False, "name"),
    ("zqbusy.com", None, False, "rate limited"),
])
async def test_only_a_readable_shopify_store_of_that_seller_passes(sites, domain, seller, ok, why):
    passed, reason = await sd.check_store(domain, seller=seller, client=sites)
    assert passed is ok and why in reason


async def test_the_job_approves_a_clients_competitor_and_a_shopping_seller_but_not_a_marketplace(admin_conn, sites, monkeypatch):
    monkeypatch.setattr(settings, "market", "US")
    offers = [{"seller": "ZQ Goods"}] * 6 + [{"seller": "Zqmart"}] * 6 + [{"seller": "Zqrejected"}] * 6 + [{"seller": "Zq Rare"}]
    reading = await admin_conn.fetchval(
        "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, offers, captured_at) "
        "VALUES ('zq test', 2840, 'en', 'done', $1::jsonb, now()) RETURNING id", json.dumps(offers))
    await admin_conn.execute(
        "INSERT INTO collector_scrape_targets (domain, source, status) VALUES ('zqclient.com', 'client', 'pending'), "
        "('zqrejected.com', 'admin', 'rejected')")
    try:
        result = await sd.discover_competitor_stores(client=sites, pause=lambda: sd.asyncio.sleep(0))
        rows = {r["domain"]: r for r in await admin_conn.fetch("SELECT * FROM collector_scrape_targets WHERE domain LIKE 'zq%'")}
        assert set(result["approved"]) == {"zqclient.com", "zqgoods.com"}
        assert rows["zqgoods.com"]["source"] == "auto" and rows["zqgoods.com"]["status"] == "approved" and rows["zqgoods.com"]["kind"] == "shopify"
        assert "6 Google Shopping offers" in rows["zqgoods.com"]["notes"]
        assert rows["zqclient.com"]["status"] == "approved" and rows["zqclient.com"]["source"] == "client"
        assert rows["zqrejected.com"]["status"] == "rejected"  # an admin's no stands
        assert "zqmart.com" not in rows and "zqrare.com" not in rows  # not a Shopify store; seen too rarely
    finally:
        await admin_conn.execute("DELETE FROM collector_scrape_targets WHERE domain LIKE 'zq%'")
        await admin_conn.execute("DELETE FROM merchant_search_prices WHERE id = $1", reading)


async def test_switched_off_nothing_is_approved(monkeypatch):
    monkeypatch.setattr(settings, "stores_auto_approve", False)
    assert (await sd.discover_competitor_stores())["skipped_disabled"] is True
