"""Competitor store catalogues through Firecrawl (app/connectors/store_catalog.py, app/connectors/firecrawl.py and the daily task): parsing,
address safety, robots.txt, the credit budgets, blocks, and the "New at" signals. Firecrawl is faked with httpx.MockTransport; the database
and the Redis budgets with in-memory stand-ins. Shapes from the 2026-10-25 probe (docs/FIRECRAWL_PROBE_2026-10-25.md)."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from app import tasks
from app.config import settings
from app.connectors import firecrawl
from app.connectors import store_catalog as sc

DAY = date(2026, 10, 25)


def shopify_page(*products):
    return "<html><body><pre>" + json.dumps({"products": list(products)}) + "</pre></body></html>"


def shopify_product(pid=1, title="Wool Runner", variants=None, **over):
    variants = variants if variants is not None else [{"price": "98.00", "compare_at_price": "110.00", "available": False}, {"price": "95.00", "compare_at_price": None, "available": True}]
    return {"id": pid, "handle": f"p-{pid}", "title": title, "vendor": "Allbirds", "product_type": "Shoes", "tags": "wool, men",
            "variants": variants, "images": [{"src": "https://cdn.example/1.jpg"}], **over}


def ld_page(offers, name="Trail Shoe", sku="TS-1", rating=None):
    node = {"@context": "https://schema.org", "@type": "Product", "name": name, "sku": sku, "brand": {"@type": "Brand", "name": "Acme"},
            "image": ["https://img.example/a.jpg"], "offers": offers}
    if rating:
        node["aggregateRating"] = rating
    return f'<html><head><script type="application/ld+json">{json.dumps({"@graph": [{"@type": "WebPage"}, node]})}</script></head><body>{"x" * 30000}</body></html>'


OG_PAGE = ('<html><head><meta property="og:title" content="Desk Lamp"><meta property="product:price:amount" content="1,299.50">'
           '<meta property="product:price:currency" content="usd"><meta property="og:image" content="https://img.example/l.jpg"></head>'
           f'<body>{"x" * 30000}</body></html>')


# --- parsing ---------------------------------------------------------------------------------------------------------------------


def test_a_shopify_product_is_one_row_at_its_cheapest_variant_in_stock_when_any_variant_is():
    (row,) = sc.parse_shopify_products({"products": [shopify_product()]}, "allbirds.com", DAY, "run1")
    assert row["product_key"] == "shopify:1" and row["url"] == "https://allbirds.com/products/p-1"
    assert (row["price"], row["compare_at_price"], row["availability"], row["currency"]) == (Decimal("95.00"), None, "in_stock", None)
    assert (row["brand"], row["product_type"], row["tags"], row["image_url"]) == ("Allbirds", "Shoes", ["wool", "men"], "https://cdn.example/1.jpg")


def test_shopify_products_without_an_id_or_a_price_are_skipped_and_a_non_catalogue_is_none():
    rows = sc.parse_shopify_products({"products": [shopify_product(pid=None), shopify_product(pid=2, variants=[{"price": None}]), shopify_product(pid=3),
                                                   shopify_product(pid=4, title="Content: Waffle Throw Blanket", variants=[{"price": "0.00", "available": True}])]}, "a.com", DAY, "r")
    assert [r["product_key"] for r in rows] == ["shopify:3"]
    assert sc.parse_shopify_products({"error": "Not Found"}, "a.com", DAY, "r") is None
    assert sc.parse_shopify_products(None, "a.com", DAY, "r") is None
    assert sc.parse_shopify_products({"products": []}, "a.com", DAY, "r") == []  # the page after the last one


def test_json_ld_product_with_offer_rating_and_a_long_title_cut_to_300():
    html = ld_page({"@type": "Offer", "price": "129.99", "priceCurrency": "USD", "availability": "https://schema.org/OutOfStock"},
                   name="T" * 400, rating={"ratingValue": "4.6", "reviewCount": "812"})
    row = sc.parse_product_page(html, "https://www.acme.com/p/trail-shoe/?utm=x", "acme.com", DAY, "r")
    assert (row["price"], row["currency"], row["availability"], row["rating"], row["reviews"]) == (Decimal("129.99"), "USD", "out_of_stock", Decimal("4.6"), 812)
    assert row["product_key"] == "sku:TS-1" and len(row["title"]) == 300 and row["url"] == "https://www.acme.com/p/trail-shoe"
    assert row["brand"] == "Acme" and row["image_url"] == "https://img.example/a.jpg"


def test_an_aggregate_offer_uses_its_low_price_and_a_page_without_a_sku_is_keyed_by_its_url():
    html = ld_page([{"@type": "AggregateOffer", "lowPrice": 49, "highPrice": 79, "priceCurrency": "USD"}], sku=None)
    row = sc.parse_product_page(html, "https://acme.com/p/x", "acme.com", DAY, "r")
    assert row["price"] == Decimal("49") and row["product_key"].startswith("url:")
    assert sc.parse_product_page(html, "https://acme.com/p/x/", "acme.com", DAY, "r")["product_key"] == row["product_key"]


def test_opengraph_is_the_fallback_and_a_page_without_a_price_gives_nothing():
    row = sc.parse_product_page(OG_PAGE, "https://acme.com/p/lamp", "acme.com", DAY, "r")
    assert (row["title"], row["price"], row["currency"]) == ("Desk Lamp", Decimal("1299.50"), "USD")
    assert sc.parse_product_page("<html><body><h1>Lamp</h1>$12</body></html>", "https://acme.com/p/lamp", "acme.com", DAY, "r") is None


def test_product_links_keep_this_markets_product_pages_once_and_honour_the_cap_and_a_stores_own_pattern():
    links = ["https://acme.com/p/a", "https://acme.com/p/a/", "https://acme.com/about", "https://acme.com/fi/fi/p/b", "https://acme.com/us/en/p/c",
             "https://evil.com/p/d", "https://shop.acme.com/products/e", "https://acme.com/p/f"]
    assert sc.product_links(links, "acme.com", None, None, 10) == ["https://acme.com/p/a", "https://acme.com/us/en/p/c", "https://shop.acme.com/products/e", "https://acme.com/p/f"]
    assert sc.product_links(links, "acme.com", None, None, 2) == ["https://acme.com/p/a", "https://acme.com/us/en/p/c"]
    assert sc.product_links(links, "acme.com", None, "/us/en/", 10) == ["https://acme.com/us/en/p/c"]
    assert sc.product_links(links + ["https://acme.com/shoe-123.html"], "acme.com", r"/[a-z-]+-\d+\.html$", None, 10) == ["https://acme.com/shoe-123.html"]


# --- address safety and blocks ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("url", ["ftp://acme.com/x", "https://user:pw@acme.com/", "https://acme.com:8443/", "http://127.0.0.1/", "https://[::1]/",
                                 "https://notacme.com/", "https://acme.com.evil.net/", "javascript:alert(1)", ""])
def test_only_approved_store_hosts_on_ordinary_ports_can_be_read(url):
    with pytest.raises(sc.UnsafeTarget):
        sc.check_url(url, {"acme.com"})


def test_an_approved_store_and_its_subdomains_can_be_read():
    assert sc.check_url("https://www.acme.com/p/1", {"acme.com"}) == "www.acme.com"
    assert sc.check_url("http://acme.com:443/", {"acme.com"}) == "acme.com"


def test_a_refusal_or_a_short_bot_wall_is_a_block_but_a_big_page_mentioning_captcha_is_not():
    page = lambda status, html: firecrawl.Page(status, None, html, 1, "basic")  # noqa: E731
    assert sc.blocked(page(403, "<html>big</html>" * 5000))
    assert sc.blocked(page(200, "<html>Pardon Our Interruption</html>"))
    assert not sc.blocked(page(200, "<script>recaptcha</script>" + "x" * 30000))


# --- the run (faked Firecrawl, database and budgets) -------------------------------------------------------------------------


class FakeFirecrawl:
    def __init__(self, pages=None, links=(), credits_left=5000, charge=1):
        self.pages, self.links, self.left, self.charge = dict(pages or {}), list(links), credits_left, charge
        self.calls: list[tuple[str, dict]] = []
        self.extracted: dict[str, dict] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        path = request.url.path
        if path.endswith("/team/credit-usage"):
            return httpx.Response(200, json={"success": True, "data": {"remainingCredits": self.left}})
        body = json.loads(request.content)
        self.calls.append((path.rsplit("/", 1)[-1], body))
        if path.endswith("/map"):
            self.left -= 1
            return httpx.Response(200, json={"success": True, "links": [{"url": u} for u in self.links]})
        if isinstance(body["formats"][0], dict):  # AI extraction: 5 credits, the answer in data.json
            self.left -= 5
            extracted = self.extracted.get(body["url"])
            return httpx.Response(200, json={"success": True, "data": {"json": extracted, "metadata": {"statusCode": 200 if extracted else 404, "url": body["url"], "creditsUsed": 5}}})
        page = self.pages.get(body["url"], (404, "<html>Not found</html>" + "x" * 30000))
        status, html = page[:2]
        final = page[2] if len(page) > 2 else body["url"]
        self.left -= self.charge
        return httpx.Response(200, json={"success": True, "data": {"rawHtml": html, "metadata": {"statusCode": status, "url": final, "creditsUsed": self.charge, "proxyUsed": body["proxy"]}}})

    def scraped(self):
        return [b["url"] for kind, b in self.calls if kind == "scrape"]


class FakeStore:
    """The engine's tables and budgets, in memory."""

    def __init__(self, targets, known=()):
        self.targets = {t["id"]: t for t in targets}
        self.snapshots: set = {(None, d, k) for d, k in known}
        self.signals: list[dict] = []
        self.budget: dict[str, int] = {}

    async def due(self, refresh_days, limit, now, generic_refresh_days=None):
        return [dict(t) for t in self.targets.values() if t["status"] == "approved" and not t["blocked_at"]][:limit]

    async def approved(self):
        return {t["domain"] for t in self.targets.values() if t["status"] == "approved"}

    async def update(self, target_id, **values):
        assert set(values) <= sc_db_columns()
        self.targets[target_id].update(values)

    async def known(self, domain):
        return {k for _, d, k in self.snapshots if d == domain}

    async def insert_snapshots(self, rows):
        new = {(r["captured_on"], r["domain"], r["product_key"]) for r in rows} - self.snapshots
        self.snapshots |= new
        return len(new)

    async def insert_signals(self, rows):
        self.signals.extend(rows)
        return len(rows)

    async def try_reserve(self, source, limit, period="month", cost=1):
        self.budget[source] = self.budget.get(source, 0) + cost
        return self.budget[source] <= limit

    async def release(self, source, cost, period="month"):
        self.budget[source] -= cost


def sc_db_columns():
    from app.db import TARGET_ENGINE_COLUMNS
    return TARGET_ENGINE_COLUMNS


def target(domain="allbirds.com", **over):
    return {"id": domain, "domain": domain, "kind": "unknown", "status": "approved", "allow_stealth": False, "product_url_pattern": None,
            "locale_path": None, "last_crawled_at": None, "consecutive_failures": 0, "blocked_at": None, "crawl_cursor": None,
            "catalogue_complete": False, "use_llm": False, **over}


@pytest.fixture
def run(monkeypatch):
    """run(fake, store) -> the run's summary, with Firecrawl and the database faked and the per-site gap at 0."""
    monkeypatch.setattr(settings, "firecrawl_api_key", "test-key")
    for name, value in {"firecrawl_credits_per_day": 150, "firecrawl_credits_per_month": 4500, "firecrawl_credit_reserve": 500,
                        "firecrawl_max_domains_per_run": 10, "firecrawl_max_pages_per_domain": 100, "firecrawl_page_gap_seconds": 0,
                        "firecrawl_max_consecutive_failures": 3}.items():
        monkeypatch.setattr(settings, name, value)
    real_client = httpx.AsyncClient

    def go(fake: FakeFirecrawl, store: FakeStore):
        monkeypatch.setattr(sc.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(fake.handler)))
        for name, fn in {"due_store_targets": store.due, "approved_store_domains": store.approved, "update_store_target": store.update,
                         "known_store_products": store.known, "insert_store_snapshots": store.insert_snapshots, "insert_raw_signals": store.insert_signals,
                         "try_reserve": store.try_reserve, "release": store.release}.items():
            monkeypatch.setattr(sc, name, fn)

        async def no_archive(*a, **k):
            return None
        monkeypatch.setattr(sc, "archive", no_archive)
        return asyncio.run(sc.run_store_catalogs(DAY))
    return go


ROBOTS_OK = (200, "User-agent: *\nDisallow: /cart\n")


def shopify_site(domain="allbirds.com", pages=2):
    site = {f"https://{domain}/robots.txt": ROBOTS_OK}
    for n in range(1, pages + 1):
        site[f"https://{domain}/products.json?limit=250&page={n}"] = (200, shopify_page(shopify_product(pid=n * 10), shopify_product(pid=n * 10 + 1)))
    site[f"https://{domain}/products.json?limit=250&page={pages + 1}"] = (200, shopify_page())
    return site


def test_a_shopify_store_is_read_page_by_page_with_the_basic_proxy_and_its_real_credits_logged(run):
    fake, store = FakeFirecrawl(shopify_site()), FakeStore([target()])
    result = run(fake, store)
    assert fake.scraped() == ["https://allbirds.com/robots.txt"] + [f"https://allbirds.com/products.json?limit=250&page={n}" for n in (1, 2, 3)]
    assert {b["proxy"] for _, b in fake.calls} == {"basic"}
    assert result["credits_used"] == 4 and result["domains"]["allbirds.com"]["credits"] == 4 and result["remaining_credits"] == 4996
    assert result["credits_at_start"] - result["remaining_credits"] == result["credits_used"]
    assert result["inserted"] == 4 and result["new_product_signals"] == 0  # a store's first read is its baseline
    t = store.targets["allbirds.com"]
    assert (t["kind"], t["product_count"], t["crawl_cursor"], t["robots_allows"], t["consecutive_failures"]) == ("shopify", 4, None, True, 0)
    assert t["last_crawled_at"] is not None and store.budget == {sc.DAY_BUDGET: 4, sc.MONTH_BUDGET: 4}


def test_a_same_day_rerun_inserts_nothing_and_a_later_read_signals_only_the_new_product_once(run):
    fake, store = FakeFirecrawl(shopify_site(pages=1)), FakeStore([target()])
    run(fake, store)
    assert run(fake, store)["inserted"] == 0 and store.signals == []
    fake.pages["https://allbirds.com/products.json?limit=250&page=1"] = (200, shopify_page(shopify_product(pid=10), shopify_product(pid=11), shopify_product(pid=99, title="Tree Dasher")))
    result = asyncio_run_next_day(run, fake, store)
    assert result["new_product_signals"] == 1
    (signal,) = store.signals
    assert signal["source"] == "firecrawl_store" and signal["external_id"] == "allbirds.com:shopify:99" and signal["collector"] == "firecrawl"
    assert signal["raw_text"] == "New at allbirds.com: Tree Dasher, 95.00" and len(signal["raw_text"]) <= 300
    assert signal["metrics"] == {"price": "95.00", "compare_at_price": None, "availability": "in_stock"}


def asyncio_run_next_day(run, fake, store):
    global DAY
    saved, DAY = DAY, DAY + timedelta(days=7)
    try:
        return run(fake, store)
    finally:
        DAY = saved


def test_new_at_needs_two_whole_catalogue_reads_so_a_bigger_sample_makes_no_signals(run, monkeypatch):
    links = [f"https://acme.com/p/{n}" for n in range(6)]
    site = {"https://acme.com/robots.txt": ROBOTS_OK, **{u: (200, ld_page({"price": "5", "priceCurrency": "USD"}, sku=f"S{n}")) for n, u in enumerate(links)}}
    fake, store = FakeFirecrawl(site, links=links), FakeStore([target("acme.com")])
    monkeypatch.setattr(settings, "firecrawl_max_pages_per_domain", 2)
    run(fake, store)
    assert store.targets["acme.com"]["catalogue_complete"] is False  # 6 product pages, 2 read: a sample
    monkeypatch.setattr(settings, "firecrawl_max_pages_per_domain", 10)
    store.targets["acme.com"]["last_crawled_at"] = datetime(2026, 10, 18, tzinfo=timezone.utc)
    result = asyncio_run_next_day(run, fake, store)
    assert result["new_product_signals"] == 0 and store.targets["acme.com"]["catalogue_complete"] is True  # 4 unseen pages, not 4 new products
    fake.links.append("https://acme.com/p/new")
    fake.pages["https://acme.com/p/new"] = (200, ld_page({"price": "7", "priceCurrency": "USD"}, name="Fresh Thing", sku="NEW"))
    store.targets["acme.com"]["last_crawled_at"] = datetime(2026, 10, 18, tzinfo=timezone.utc)
    result = asyncio_run_next_day(run, fake, store)
    assert result["new_product_signals"] == 1 and store.signals[0]["external_id"] == "acme.com:sku:NEW"


def test_the_anti_bot_proxy_is_sent_only_for_a_store_an_admin_allowed(run):
    fake = FakeFirecrawl({**shopify_site("allbirds.com", 1), **shopify_site("gymshark.com", 1)})
    run(fake, FakeStore([target("allbirds.com"), target("gymshark.com", allow_stealth=True)]))
    proxies = {(b["url"].split("/")[2], b["proxy"]) for _, b in fake.calls}
    assert proxies == {("allbirds.com", "basic"), ("gymshark.com", "auto")}


@pytest.mark.parametrize("budget, reason", [("firecrawl_credits_per_day", "day budget"), ("firecrawl_credits_per_month", "month budget")])
def test_a_used_up_budget_stops_the_run_before_any_call(run, monkeypatch, budget, reason):
    monkeypatch.setattr(settings, budget, 0)
    fake, store = FakeFirecrawl(shopify_site()), FakeStore([target()])
    result = run(fake, store)
    assert fake.calls == [] and result["stopped"] == reason and result["credits_used"] == 0
    assert set(store.budget.values()) == {0}  # refused claims are given back
    assert store.targets["allbirds.com"]["consecutive_failures"] == 0  # our budget is not the store's failure


def test_the_credit_reserve_stops_the_run_before_any_call(run):
    fake, store = FakeFirecrawl(shopify_site(), credits_left=400), FakeStore([target()])
    result = run(fake, store)
    assert fake.calls == [] and result["stopped"] == "credit reserve"


def test_a_store_cut_short_by_the_day_budget_keeps_a_cursor_and_resumes_there(run, monkeypatch):
    monkeypatch.setattr(settings, "firecrawl_credits_per_day", 2)  # robots.txt + page 1
    fake, store = FakeFirecrawl(shopify_site(pages=2)), FakeStore([target()])
    result = run(fake, store)
    t = store.targets["allbirds.com"]
    assert result["stopped"] == "day budget" and t["crawl_cursor"] == {"page": 2, "products": 2} and t["last_crawled_at"] is None and result["inserted"] == 2
    monkeypatch.setattr(settings, "firecrawl_credits_per_day", 150)
    store.budget.clear()
    fake.calls.clear()
    run(fake, store)
    assert fake.scraped()[1:] == ["https://allbirds.com/products.json?limit=250&page=2", "https://allbirds.com/products.json?limit=250&page=3"]
    assert t["crawl_cursor"] is None and t["last_crawled_at"] is not None and t["product_count"] == 4  # both runs' products


def test_a_huge_shopify_catalogue_is_read_up_to_the_page_cap_and_a_budget_stop_keeps_its_kind(run, monkeypatch):
    # Live smoke 2026-10-26: gymshark.com had 29+ full pages; the day budget stopped it and the kind was lost.
    monkeypatch.setattr(settings, "firecrawl_max_pages_per_domain", 3)
    fake, store = FakeFirecrawl(shopify_site(pages=10)), FakeStore([target()])
    result = run(fake, store)
    t = store.targets["allbirds.com"]
    assert len(fake.scraped()) == 4 and result["domains"]["allbirds.com"]["capped"] is True  # robots.txt + 3 pages
    assert (t["kind"], t["crawl_cursor"], t["product_count"]) == ("shopify", None, 6)

    monkeypatch.setattr(settings, "firecrawl_max_pages_per_domain", 100)
    monkeypatch.setattr(settings, "firecrawl_credits_per_day", 3)
    store = FakeStore([target()])
    run(fake, store)
    assert store.targets["allbirds.com"]["kind"] == "shopify" and store.targets["allbirds.com"]["crawl_cursor"] == {"page": 3, "products": 4}


def test_a_store_that_blocks_is_counted_then_dropped_at_the_threshold(run):
    site = {"https://hoka.com/robots.txt": (403, "<html>Access Denied</html>"), "https://hoka.com/products.json?limit=250&page=1": (403, "<html>Access Denied</html>")}
    fake, store = FakeFirecrawl(site), FakeStore([target("hoka.com")])
    for expected in (1, 2):
        run(fake, store)
        assert store.targets["hoka.com"]["consecutive_failures"] == expected and store.targets["hoka.com"]["blocked_at"] is None
    run(fake, store)
    t = store.targets["hoka.com"]
    assert t["consecutive_failures"] == 3 and t["blocked_at"] is not None and "blocked" in t["last_error"]
    fake.calls.clear()
    assert run(fake, store) == {"due": 0} and fake.calls == []  # dropped: never read again until an admin unblocks it


def test_a_bot_wall_on_products_json_falls_back_to_the_product_pages(run):
    # Probe 2026-10-25: rei.com answered products.json with a bot page while its product pages read fine.
    site = {"https://rei.com/robots.txt": ROBOTS_OK, "https://rei.com/products.json?limit=250&page=1": (200, "<html>Pardon Our Interruption</html>"),
            "https://rei.com/p/tent": (200, ld_page({"price": "199", "priceCurrency": "USD"}, sku="T1"))}
    fake, store = FakeFirecrawl(site, links=["https://rei.com/p/tent"]), FakeStore([target("rei.com")])
    result = run(fake, store)
    assert result["domains"]["rei.com"]["kind"] == "generic" and result["inserted"] == 1
    assert store.targets["rei.com"]["consecutive_failures"] == 0  # some products were read: not a failed read


def test_a_store_refusing_its_product_pages_stops_after_three_in_a_row(run):
    links = [f"https://acme.com/p/{n}" for n in range(10)]
    site = {"https://acme.com/robots.txt": ROBOTS_OK, **{u: (403, "<html>Access Denied</html>") for u in links}}
    fake, store = FakeFirecrawl(site, links=links), FakeStore([target("acme.com")])
    result = run(fake, store)
    assert result["domains"]["acme.com"]["pages"] == 5  # robots.txt, products.json, then 3 refused product pages
    assert store.targets["acme.com"]["consecutive_failures"] == 1


def test_a_dropped_connection_skips_that_page_and_the_run_goes_on(run):
    links = ["https://acme.com/p/1", "https://acme.com/p/2"]
    site = {"https://acme.com/robots.txt": ROBOTS_OK, links[1]: (200, ld_page({"price": "5", "priceCurrency": "USD"}, sku="B"))}
    fake = FakeFirecrawl(site, links=links)
    handler = fake.handler

    def flaky(request):
        if request.url.path.endswith("/scrape") and json.loads(request.content)["url"] == links[0]:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return handler(request)
    fake.handler = flaky
    store = FakeStore([target("acme.com")])
    result = run(fake, store)
    assert result["domains"]["acme.com"]["network_errors"] == 1 and result["inserted"] == 1 and result["stopped"] is None


def test_a_failed_site_map_call_leaves_the_store_for_the_next_run_without_a_failure(run):
    site = {"https://acme.com/robots.txt": ROBOTS_OK}
    fake = FakeFirecrawl(site)
    handler = fake.handler

    def no_dns(request):
        if request.url.path.endswith("/map"):
            raise httpx.ConnectError("[Errno -5] No address associated with hostname")
        return handler(request)
    fake.handler = no_dns
    store = FakeStore([target("acme.com"), target("wildone.com")])
    fake.pages.update(shopify_site("wildone.com", 1))
    result = run(fake, store)
    t = store.targets["acme.com"]
    assert result["domains"]["acme.com"]["network_errors"] == 1 and t["consecutive_failures"] == 0 and t["last_crawled_at"] is None
    assert result["domains"]["wildone.com"]["finished"] is True  # the run went on to the next store


def test_a_redirect_to_a_store_that_is_not_approved_is_refused(run):
    site = {"https://acme.com/robots.txt": ROBOTS_OK, "https://acme.com/products.json?limit=250&page=1": (200, shopify_page(shopify_product()), "https://evil.net/products.json")}
    fake, store = FakeFirecrawl(site), FakeStore([target("acme.com")])
    result = run(fake, store)
    assert result["domains"]["acme.com"]["refused"] == 1 and result["inserted"] == 0


def test_robots_txt_that_disallows_everything_blocks_the_store_after_one_map(run):
    site = {"https://acme.com/robots.txt": (200, "User-agent: *\nDisallow: /\n")}
    fake, store = FakeFirecrawl(site, links=["https://acme.com/p/1"]), FakeStore([target("acme.com")])
    result = run(fake, store)
    t = store.targets["acme.com"]
    assert fake.scraped() == ["https://acme.com/robots.txt"] and [k for k, _ in fake.calls] == ["scrape", "map"]
    assert t["robots_allows"] is False and t["blocked_at"] is not None and result["inserted"] == 0


def test_a_generic_store_reads_its_product_pages_and_drops_another_currency(run):
    site = {"https://acme.com/robots.txt": ROBOTS_OK,
            "https://acme.com/p/1": (200, ld_page({"price": "10", "priceCurrency": "USD"}, sku="A1")),
            "https://acme.com/p/2": (200, ld_page({"price": "9", "priceCurrency": "EUR"}, sku="A2")),
            "https://acme.com/p/3": (200, OG_PAGE)}
    links = ["https://acme.com/p/1", "https://acme.com/p/2", "https://acme.com/p/3", "https://acme.com/blog/x"]
    fake, store = FakeFirecrawl(site, links=links), FakeStore([target("acme.com")])
    result = run(fake, store)
    summary = result["domains"]["acme.com"]
    assert (summary["kind"], summary["products"], summary["other_currency"], summary["credits"]) == ("generic", 2, 1, 6)  # robots, products.json, map, 3 pages
    assert store.targets["acme.com"]["kind"] == "generic" and store.targets["acme.com"]["product_count"] == 2


def test_the_pages_of_one_store_are_read_at_least_the_gap_apart(run, monkeypatch):
    monkeypatch.setattr(settings, "firecrawl_page_gap_seconds", 0.05)
    sleeps = []
    real_sleep = asyncio.sleep

    async def sleep(seconds):
        sleeps.append(seconds)
        await real_sleep(seconds)
    monkeypatch.setattr(sc.asyncio, "sleep", sleep)
    run(FakeFirecrawl(shopify_site(pages=1)), FakeStore([target()]))
    assert len(sleeps) == 2 and all(0 < s <= 0.05 for s in sleeps)  # 3 calls, 2 waits


def test_ai_extraction_gives_a_row_only_with_a_positive_price():
    row = sc.parse_extracted({"name": "Crutchfield Speaker", "price": 349.99, "currency": "usd", "availability": "in_stock", "sku": "CR-1"},
                             "https://crutchfield.com/p_1/x.html", "crutchfield.com", DAY, "r")
    assert (row["product_key"], row["price"], row["currency"], row["availability"]) == ("sku:CR-1", Decimal("349.99"), "USD", "in_stock")
    assert sc.parse_extracted({"name": "x", "price": 0}, "https://a.com/p/1", "a.com", DAY, "r") is None
    assert sc.parse_extracted({"name": "x", "availability": "maybe", "price": "12.5"}, "https://a.com/p/1", "a.com", DAY, "r")["availability"] == "unknown"
    assert sc.parse_extracted(None, "https://a.com/p/1", "a.com", DAY, "r") is None


def test_a_store_flagged_for_ai_extraction_is_read_only_that_way_up_to_the_daily_page_cap(run, monkeypatch):
    links = [f"https://crutchfield.com/p/{n}" for n in range(3)]
    fake = FakeFirecrawl({"https://crutchfield.com/robots.txt": ROBOTS_OK}, links=links)
    fake.extracted = {u: {"name": f"Speaker {n}", "price": 100 + n, "currency": "USD", "availability": "in_stock"} for n, u in enumerate(links)}
    store = FakeStore([target("crutchfield.com", use_llm=True)])
    monkeypatch.setattr(settings, "firecrawl_llm_pages_per_day", 2)
    result = run(fake, store)
    summary = result["domains"]["crutchfield.com"]
    assert (summary["llm_pages"], summary["products"], summary["finished"]) == (2, 2, False)  # the third page waits for tomorrow's cap
    assert summary["credits"] == 1 + 1 + 1 + 2 * 5  # robots.txt, products.json, map, two AI pages at 5
    assert [b["url"] for k, b in fake.calls if k == "scrape" and isinstance(b["formats"][0], dict)] == links[:2]  # no plain scrape first
    assert store.targets["crutchfield.com"]["crawl_cursor"]["urls"] == links[2:]


def test_a_store_flagged_for_ai_extraction_waits_without_any_call_while_the_cap_is_zero(run):
    fake, store = FakeFirecrawl(), FakeStore([target("crutchfield.com", use_llm=True)])
    result = run(fake, store)
    assert result == {"due": 0, "waiting_for_llm_pages": ["crutchfield.com"]} and fake.calls == []


def test_stores_are_read_in_parallel_lanes_but_each_store_one_request_at_a_time(run, monkeypatch):
    monkeypatch.setattr(settings, "firecrawl_max_parallel_domains", 3)
    domains = ["a1.com", "a2.com", "a3.com"]
    fake = FakeFirecrawl({k: v for d in domains for k, v in shopify_site(d, 2).items()})
    sync_handler, flight, peak = fake.handler, {}, {"all": 0, "per_store": 0}

    async def slow(request):
        if not request.url.path.endswith("/scrape"):
            return sync_handler(request)
        host = json.loads(request.content)["url"].split("/")[2]
        flight[host] = flight.get(host, 0) + 1
        peak["all"] = max(peak["all"], sum(flight.values()))
        peak["per_store"] = max(peak["per_store"], flight[host])
        await asyncio.sleep(0.02)
        flight[host] -= 1
        return sync_handler(request)
    fake.handler = slow
    result = run(fake, FakeStore([target(d) for d in domains]))
    assert all(result["domains"][d]["finished"] for d in domains) and result["inserted"] == 12
    assert peak["all"] >= 2 and peak["per_store"] == 1


# --- the task's stops --------------------------------------------------------------------------------------------------------


def test_the_task_does_nothing_while_the_switch_or_the_flag_is_off(monkeypatch):
    called = []

    async def must_not_run(*a, **k):
        called.append(1)
    monkeypatch.setattr("app.connectors.store_catalog.run_store_catalogs", must_not_run)
    monkeypatch.setattr(settings, "firecrawl_connector_enabled", False)
    assert asyncio.run(tasks._run_store_catalogs()) == {"skipped_disabled": True}
    monkeypatch.setattr(settings, "firecrawl_connector_enabled", True)
    monkeypatch.setattr(settings, "firecrawl_api_key", "")
    assert "FIRECRAWL_API_KEY" in asyncio.run(tasks._run_store_catalogs())["reason"]
    monkeypatch.setattr(settings, "firecrawl_api_key", "k")

    async def off(name):
        return False
    monkeypatch.setattr(tasks, "switch_is_on", off)
    assert asyncio.run(tasks._run_store_catalogs()) == {"skipped_disabled": True}
    assert called == []


def test_the_collector_runs_daily_at_03_utc():
    from app.celery_app import celery_app
    s = celery_app.conf.beat_schedule["run-store-catalogs"]
    assert s["task"] == "app.tasks.run_store_catalogs" and sorted(s["schedule"].hour) == [3] and sorted(s["schedule"].minute) == [0]
