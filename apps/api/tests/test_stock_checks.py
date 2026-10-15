"""Competitor stock (app/stock_checks.py, app/tasks/stock_checks.py, the price-event kind competitor_out_of_stock): which listings are looked
up, once for every client following the phrase and about weekly, what is stored, and when a competitor running out becomes an alert."""

import json
import uuid

import pytest

from app import stock_checks as sc
from app.config import settings
from app.connectors.dataforseo_merchant import PostedTask, TaskResult
from app.tasks import price_events as events_task
from app.tasks import stock_checks as task


def offer(price, seller, listing="L0", currency="USD", title="Cricket bat"):
    return {"title": title, "price": float(price), "currency": currency, "seller": seller, "listing_id": listing, "url": None}


def market(listings=("A", "B", "C", "D")):
    """A wide market (20+ offers, 8+ sellers): the cheapest offers belong to the listings in order, the rest have none."""
    named = [offer(90 + i, f"Shop{i}", listing=l) for i, l in enumerate(listings)]
    return named + [offer(100 + i, f"S{i % 10}", listing=None) for i in range(20)]


# --- the rules ---------------------------------------------------------------------------------------------------------------------


def test_the_cheapest_comparable_listings_are_looked_up_one_row_per_listing():
    offers = market(("A", "B", "C", "D")) + [offer(95, "Other seller", listing="A")]
    assert [l["listing_id"] for l in sc.stock_listings(offers)] == ["A", "B", "C"]
    assert [l["listing_id"] for l in sc.stock_listings(offers, limit=5)] == ["A", "B", "C", "D"]
    assert sc.stock_listings([offer(10, "x", listing=None)]) == []


@pytest.mark.parametrize("value, out", [("in_stock", False), ("out_of_stock", True), ("Out of stock", True), ("sold_out", True),
                                        ("limited_availability", False), (None, False), ("", False), ("discontinued", True)])
def test_what_counts_as_out_of_stock(value, out):
    assert sc.is_out(value) is out


def test_only_a_seller_in_stock_before_and_out_now_counts_not_one_that_left_the_page():
    before = [{"name": "Walmart", "availability": "in_stock"}, {"name": "Target", "availability": "in_stock"},
              {"name": "eBay", "availability": "out_of_stock"}, {"name": "Gone Shop", "availability": "in_stock"}]
    after = [{"name": "Walmart", "availability": "out_of_stock", "price": 19.99, "currency": "USD"}, {"name": "Target", "availability": "in_stock"},
             {"name": "eBay", "availability": "out_of_stock"}, {"name": "New Shop", "availability": "out_of_stock"}]
    assert [s["name"] for s in sc.newly_out(before, after)] == ["Walmart"]


def test_the_alert_says_who_ran_out_of_what_and_when_it_was_in_stock():
    found = sc.event("Bolt Cricket Bat", [{"name": "Walmart", "price": 19.99, "currency": "USD"}], "2026-10-07")
    assert found["kind"] == "competitor_out_of_stock"
    assert found["headline"] == "Walmart is out of stock of “Bolt Cricket Bat” (listed at $19.99); in stock on 2026-10-07."
    two = sc.event(None, [{"name": "Walmart"}, {"name": "Target"}], "2026-10-07")
    assert two["headline"].startswith("Walmart, Target are out of stock of “a competing listing”;")
    assert two["details"]["sellers"] == ["Walmart", "Target"]


# --- the scheduled lookups ---------------------------------------------------------------------------------------------------------


class FakeMerchant:
    def __init__(self, sellers=None):
        self.posted, self.sellers = [], sellers or {}

    async def product_info(self, listing_id, location_code=None, language_code=None):
        self.posted.append((listing_id, location_code, language_code))
        return PostedTask(task_id=f"t-{listing_id}-{len(self.posted)}", cost_usd=0.002)

    async def get_task(self, kind, task_id):
        listing = task_id.split("-")[1]
        if listing == "PENDING":
            return TaskResult("pending")
        if listing not in self.sellers:
            return TaskResult("error", message="40102: no results")
        page = {"type": "product_info_element", "product_id": listing, "title": f"Listing {listing}",
                "sellers": [{"title": n, "price": {"current": p, "currency": "USD"}, "product_availability": a} for n, a, p in self.sellers[listing]]}
        return TaskResult("done", result={"items": [page]})


@pytest.fixture
async def followed(admin_conn, make_org):
    """Two clients following the same phrase in the US, and its newest reading; removes what the test made in the shared tables."""
    keyword = f"cricket bat {uuid.uuid4().hex[:8]}"
    tag = uuid.uuid4().hex[:4].upper()
    listings = tuple(f"{tag}{c}" for c in "ABCD")
    orgs = []
    for _ in range(2):
        org = await make_org()
        orgs.append(org)
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, source, status, price, attributes) VALUES ($1, 'Bat', 'manual', 'active', 100, $2::jsonb) RETURNING id",
            org, json.dumps({"search_query": [keyword]}))
        await admin_conn.execute(
            "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')",
            pid, org, keyword)
    reading = await admin_conn.fetchval(
        "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, currency, offers, offers_count, captured_at) "
        "VALUES ($1, 2840, 'en', 'done', 'USD', $2::jsonb, 24, now()) RETURNING id", keyword, json.dumps(market(listings)))
    yield type("F", (), {"keyword": keyword, "orgs": orgs, "listings": listings, "reading": reading})
    await admin_conn.execute("DELETE FROM competitor_stock_checks WHERE keyword = $1", keyword)
    await admin_conn.execute("DELETE FROM price_events WHERE reading_id = $1", reading)
    await admin_conn.execute("DELETE FROM merchant_search_prices WHERE keyword = $1", keyword)


async def test_the_three_cheapest_listings_are_looked_up_once_for_every_client_and_not_again_within_six_days(followed, admin_conn):
    api = FakeMerchant()
    out = await task.plan_stock_checks(api)
    assert out["posted"] == 3 and sorted(api.posted) == sorted((l, 2840, "en") for l in followed.listings[:3])  # two clients, one lookup
    assert await admin_conn.fetchval("SELECT count(*) FROM competitor_stock_checks WHERE keyword = $1 AND status = 'pending'", followed.keyword) == 3
    assert (await task.plan_stock_checks(api))["posted"] == 0  # already looked up this week
    await admin_conn.execute("UPDATE competitor_stock_checks SET posted_at = now() - interval '7 days', status = 'done' WHERE keyword = $1", followed.keyword)
    assert (await task.plan_stock_checks(api))["posted"] == 3  # a week later: again


async def test_the_lookups_stop_at_the_daily_cap_and_when_switched_off(followed, monkeypatch):
    api = FakeMerchant()
    monkeypatch.setattr(settings, "stock_checks_per_day", 1)
    out = await task.plan_stock_checks(api)
    assert out["posted"] == 1 and "daily cap" in out["stopped"]
    monkeypatch.setattr(settings, "competitor_stock_checks_enabled", False)
    assert "switched off" in (await task.plan_stock_checks(api))["skipped"]
    monkeypatch.setattr(settings, "competitor_stock_checks_enabled", True)
    monkeypatch.setattr(settings, "competitor_pricing_enabled", False)
    assert "switched off" in (await task.plan_stock_checks(api))["skipped"]


async def test_finished_lookups_store_each_seller_and_its_stock_and_failures_are_marked(followed, admin_conn):
    a, b, c = followed.listings[:3]
    api = FakeMerchant(sellers={a: [("Walmart", "in_stock", 19.99), ("Target", "out_of_stock", 21.0)], b: [("eBay", "in_stock", 18.5)]})
    await task.plan_stock_checks(api)
    await admin_conn.execute("UPDATE competitor_stock_checks SET task_id = 't-PENDING-0' WHERE listing_id = $1", c)  # still running
    out = await task.poll_stock_checks(api)
    assert out == {"done": 2, "failed": 0}
    row = await admin_conn.fetchrow("SELECT status, sellers, title, captured_at FROM competitor_stock_checks WHERE listing_id = $1", a)
    assert row["status"] == "done" and row["captured_at"] is not None and row["title"] == "Cricket bat"
    assert json.loads(row["sellers"]) == [{"name": "Walmart", "availability": "in_stock", "price": 19.99, "currency": "USD"},
                                          {"name": "Target", "availability": "out_of_stock", "price": 21.0, "currency": "USD"}]
    assert await admin_conn.fetchval("SELECT status FROM competitor_stock_checks WHERE listing_id = $1", c) == "pending"
    await admin_conn.execute("UPDATE competitor_stock_checks SET task_id = $2 WHERE listing_id = $1", c, f"t-{c}-9")
    assert (await task.poll_stock_checks(api)) == {"done": 0, "failed": 1}  # no page for it
    assert await admin_conn.fetchval("SELECT error FROM competitor_stock_checks WHERE listing_id = $1", c) == "40102: no results"


async def check(admin_conn, keyword, listing, sellers, days_ago):
    await admin_conn.execute(
        "INSERT INTO competitor_stock_checks (listing_id, location_code, language_code, keyword, title, status, sellers, posted_at, captured_at) "
        "VALUES ($1, 2840, 'en', $2, $3, 'done', $4::jsonb, now() - make_interval(days => $5), now() - make_interval(days => $5))",
        listing, keyword, f"Listing {listing}", json.dumps(sellers), days_ago)


async def test_a_competitor_running_out_since_last_week_is_one_alert_per_product_and_reading(followed, admin_conn, monkeypatch):
    async def no_delivery(db, rule, message):
        return "sent", ""

    monkeypatch.setattr(events_task, "_attempt_channel_delivery", no_delivery)
    a = followed.listings[0]
    await check(admin_conn, followed.keyword, a, [{"name": "Walmart", "availability": "in_stock", "price": 19.99, "currency": "USD"}], 7)
    await check(admin_conn, followed.keyword, a, [{"name": "Walmart", "availability": "out_of_stock", "price": 19.99, "currency": "USD"}], 0)
    for org in followed.orgs:  # both clients follow the phrase: each is told
        new, _ = await events_task._evaluate_org(org)
        assert new == 1
        row = await admin_conn.fetchrow("SELECT kind, headline, reading_id FROM price_events WHERE organization_id = $1", org)
        assert (row["kind"], row["reading_id"]) == ("competitor_out_of_stock", followed.reading)
        assert row["headline"].startswith(f"Walmart is out of stock of “Listing {a}” (listed at $19.99); in stock on ")
        assert (await events_task._evaluate_org(org))[0] == 0  # the same reading: not again


async def test_no_alert_when_the_seller_was_already_out_or_there_is_one_lookup_only(followed, admin_conn, monkeypatch):
    async def no_delivery(db, rule, message):
        return "sent", ""

    monkeypatch.setattr(events_task, "_attempt_channel_delivery", no_delivery)
    a, b = followed.listings[:2]
    await check(admin_conn, followed.keyword, a, [{"name": "Walmart", "availability": "out_of_stock"}], 7)
    await check(admin_conn, followed.keyword, a, [{"name": "Walmart", "availability": "out_of_stock"}], 0)
    await check(admin_conn, followed.keyword, b, [{"name": "Target", "availability": "out_of_stock"}], 0)  # nothing to compare with
    assert (await events_task._evaluate_org(followed.orgs[0]))[0] == 0


def test_the_cheapest_are_picked_whatever_order_the_offers_come_in():
    offers = list(reversed(market(("A", "B", "C", "D"))))
    assert [l["listing_id"] for l in sc.stock_listings(offers)] == ["A", "B", "C"]


async def test_a_failed_lookup_is_tried_again_at_the_next_run_not_a_week_later(followed, admin_conn):
    api = FakeMerchant()
    await task.plan_stock_checks(api)
    await admin_conn.execute("UPDATE competitor_stock_checks SET status = 'failed' WHERE listing_id = $1", followed.listings[0])
    assert (await task.plan_stock_checks(api))["posted"] == 1 and api.posted[-1][0] == followed.listings[0]


async def test_a_lookup_still_running_does_not_hide_the_alert_from_the_two_finished_ones(followed, admin_conn, monkeypatch):
    async def no_delivery(db, rule, message):
        return "sent", ""

    monkeypatch.setattr(events_task, "_attempt_channel_delivery", no_delivery)
    a = followed.listings[0]
    await check(admin_conn, followed.keyword, a, [{"name": "Walmart", "availability": "in_stock"}], 7)
    await check(admin_conn, followed.keyword, a, [{"name": "Walmart", "availability": "out_of_stock"}], 1)
    await admin_conn.execute(
        "INSERT INTO competitor_stock_checks (listing_id, location_code, language_code, keyword, status, task_id) VALUES ($1, 2840, 'en', $2, 'pending', 't')",
        a, followed.keyword)
    assert (await events_task._evaluate_org(followed.orgs[0]))[0] == 1
