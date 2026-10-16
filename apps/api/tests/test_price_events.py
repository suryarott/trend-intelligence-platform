"""Competitor pricing phase 2: what changed between two market readings (pure rules), the hourly job that keeps those changes as events and
sends them through the client's opted-in alert rules, and the whole-catalogue Pricing overview with its CSV and events list."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.price_events import MARKET_MOVED_MIN_PCT, UNDERCUT_MIN_PCT, detect, money, rule_wants
from app.routers import pricing_overview as overview
from app.tasks import price_events as task


def offer(price, seller, title="Cricket bat", currency="USD"):
    return {"title": title, "price": float(price), "currency": currency, "seller": seller, "listing_id": None, "url": None}


def market(start=96, step=4, count=24, sellers=10, currency="USD", cheapest_seller=None):
    """A wide market (high confidence: 20+ offers from 8+ sellers) whose cheapest offer is `start`."""
    offers = [offer(start + step * i, f"S{i % sellers}", currency=currency) for i in range(count)]
    if cheapest_seller:
        offers[0]["seller"] = cheapest_seller
    return offers


def scaled(offers, factor):
    return [{**o, "price": round(o["price"] * factor, 2)} for o in offers]


def kinds(events):
    return sorted(e["kind"] for e in events)


# --- the rules ---------------------------------------------------------------------------------------------------------------------


def test_a_competitor_newly_below_the_clients_price_is_an_undercut_with_the_seller_and_the_gap():
    before = market(96)  # cheapest 96: not 5% below a price of 100
    after = market(96)
    after[0] = offer(88, "Bolt Cricket")  # now 12% below
    (event,) = detect(before, after, 100.0, "USD")
    assert event["kind"] == "undercut" and event["details"]["seller"] == "Bolt Cricket" and event["details"]["gap_pct"] == 12.0
    assert event["headline"] == "Bolt Cricket lists a similar product at $88.00, 12% below your $100.00."


def test_an_undercut_needs_a_change_a_price_the_client_can_compare_and_a_gap_of_five_percent():
    before, after = market(96), market(96)
    after[0] = offer(88, "Bolt Cricket")
    assert detect(None, after, 100.0, "USD") == []  # a first reading is not a change
    assert detect(market(88), after, 100.0, "USD") == []  # it was already that cheap last time
    assert detect(before, after, None, "USD") == [] and detect(before, after, 0, "USD") == []  # no price to compare
    assert detect(before, after, 100.0, "GBP") == []  # the client's price is in another currency: nothing is converted
    close_before, close_after = market(99), market(99)
    close_after[0] = offer(96, "Bolt Cricket")  # 4% below 100 is under the 5% minimum
    assert detect(close_before, close_after, 100.0, "USD") == []
    assert UNDERCUT_MIN_PCT == 5.0


def test_the_typical_price_moving_ten_percent_either_way_is_an_event_and_less_is_not():
    base = market(96)
    up, = detect(base, scaled(base, 1.12), None, None)
    assert up["kind"] == "market_moved" and up["details"]["pct"] == 12.0 and "moved up 12%" in up["headline"]
    down, = detect(base, scaled(base, 0.85), None, None)
    assert down["details"]["pct"] == -15.0 and "moved down 15%" in down["headline"]
    assert detect(base, scaled(base, 1.08), None, None) == [] and MARKET_MOVED_MIN_PCT == 10.0


def test_the_cheapest_competitor_disappearing_is_reported_with_what_the_lowest_is_now():
    before = market(96, cheapest_seller="Bolt Cricket")
    after = [o for o in before if o["seller"] != "Bolt Cricket"]
    after += [offer(190 + i, f"S{i}") for i in range(3)]  # keep the market wide
    (event,) = [e for e in detect(before, after, None, None) if e["kind"] == "cheapest_gone"]
    assert event["details"]["seller"] == "Bolt Cricket" and event["details"]["new_lowest"] == min(o["price"] for o in after)
    assert "no longer among the offers" in event["headline"]
    still_there = list(before)
    assert [e for e in detect(before, still_there, None, None) if e["kind"] == "cheapest_gone"] == []
    nameless = market(96)
    nameless[0]["seller"] = None  # no seller to say is gone
    assert [e for e in detect(nameless, nameless[1:] + [offer(300, "X")], None, None) if e["kind"] == "cheapest_gone"] == []


def test_a_market_that_can_no_longer_be_read_is_lost_but_only_if_it_was_a_real_market_before():
    (event,) = detect(market(96), [offer(100, "A"), offer(110, "B")], 100.0, "USD")
    assert event["kind"] == "market_lost" and event["details"] == {"offers_before": 24, "offers_now": 2}
    thin = [offer(100 + i, f"S{i}") for i in range(4)]  # 4 offers: already low confidence
    assert detect(thin, [], 100.0, "USD") == []
    assert detect([], [offer(1, "A")] * 5, 100.0, "USD") == []  # nothing comparable before


def test_a_low_confidence_reading_never_claims_a_change_in_either_direction():
    thin = [offer(100 + 5 * i, f"S{i % 2}") for i in range(6)]  # 6 offers from 2 sellers: low
    assert detect(market(96), scaled(thin, 2), 100.0, "USD") == []
    assert detect(scaled(thin, 2), market(96), 100.0, "USD") == []


def test_money_is_shown_in_the_markets_currency_symbol_and_other_currencies_by_code():
    assert money(1254.99, "USD") == "$1,254.99" and money(5, "GBP") == "£5.00" and money(5, "INR") == "₹5.00" and money(5, "CHF") == "CHF 5.00" and money(5, "AUD") == "A$5.00" and money(5, None) == "5.00"


def test_an_alert_rule_can_raise_the_threshold_and_pick_kinds_but_never_lower_it():
    details = {"gap_pct": 7.0, "pct": -12.0}
    assert rule_wants({"metric": "price_event"}, "undercut", details)
    assert rule_wants({"metric": "price_event", "undercut_pct": 5}, "undercut", details)
    assert not rule_wants({"metric": "price_event", "undercut_pct": 10}, "undercut", details)
    assert not rule_wants({"metric": "price_event", "market_moved_pct": 15}, "market_moved", details)  # the size counts, not the direction
    assert rule_wants({"metric": "price_event", "market_moved_pct": 12}, "market_moved", details)
    assert not rule_wants({"metric": "price_event", "kinds": ["cheapest_gone"]}, "undercut", details)
    assert rule_wants({"metric": "price_event", "kinds": ["market_lost"]}, "market_lost", {})
    assert rule_wants({"metric": "price_event", "undercut_pct": "not a number"}, "undercut", details)  # a bad value is zero, not a crash


# --- the hourly job ----------------------------------------------------------------------------------------------------------------


class Delivery:
    """Replaces the alert rules' email/webhook delivery and remembers every message."""

    def __init__(self, monkeypatch, status="sent"):
        self.sent, self.status = [], status
        outer = self

        async def deliver(db, rule, message):
            outer.sent.append((rule.name, message))
            return outer.status, ""

        monkeypatch.setattr(task, "_attempt_channel_delivery", deliver)


@pytest.fixture
async def shop(admin_conn, make_org):
    """Makes an organization with followed products and market readings, and removes what the test created in the shared tables."""
    keywords = []

    async def product(org, price, *, name="Premium Cricket Bat", status="active", sku=None):
        keyword = f"cricket bat {uuid.uuid4().hex[:8]}"
        keywords.append(keyword)
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status, price, attributes) VALUES ($1, $2, $3, 'manual', $4, $5, $6::jsonb) RETURNING id",
            org, name, sku or f"SKU-{uuid.uuid4().hex[:6]}", status, price, json.dumps({"search_query": [keyword]}))
        await admin_conn.execute(
            "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')",
            pid, org, keyword)
        return pid, keyword

    async def reading(keyword, offers, days_ago=0.0, status="done", error=None):
        return await admin_conn.fetchval(
            "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, currency, offers, offers_count, error, created_at, captured_at) "
            "VALUES ($1, 2840, 'en', $2, 'USD', $3::jsonb, $4, $5, now() - make_interval(secs => $6), CASE WHEN $2::varchar = 'done' THEN now() - make_interval(secs => $6) END) RETURNING id",
            keyword, status, json.dumps(offers), len(offers), error, days_ago * 86400)

    async def rule(org, rule_json, name="Price rule", channel="webhook"):
        return await admin_conn.fetchval(
            "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url) VALUES ($1, $2, $3::jsonb, $4, 'https://hooks.example.com/x') RETURNING id",
            org, name, json.dumps(rule_json), channel)

    yield type("Shop", (), {"org": staticmethod(make_org), "product": staticmethod(product), "reading": staticmethod(reading), "rule": staticmethod(rule)})
    for keyword in keywords:
        await admin_conn.execute("DELETE FROM merchant_search_prices WHERE keyword = $1", keyword)


async def events_of(admin_conn, pid):
    return await admin_conn.fetch("SELECT * FROM price_events WHERE product_id = $1 ORDER BY kind", pid)


async def test_a_new_reading_that_differs_becomes_events_kept_once_and_not_repeated_by_the_next_run(admin_conn, shop, monkeypatch):
    delivery = Delivery(monkeypatch)
    org = await shop.org()
    pid, kw = await shop.product(org, 100.0)
    await shop.reading(kw, market(96), days_ago=7)
    new = market(96)
    new[0] = offer(88, "Bolt Cricket")
    latest = await shop.reading(kw, new, days_ago=0)
    try:
        assert await task._evaluate_org(org) == (1, 0)  # one undercut; nobody asked to be told
        (row,) = await events_of(admin_conn, pid)
        assert (row["kind"], row["reading_id"], row["notify_status"]) == ("undercut", latest, "skipped")
        assert "Bolt Cricket lists a similar product at $88.00, 12% below your $100.00." == row["headline"]
        assert json.loads(row["details"])["gap_pct"] == 12.0
        assert await task._evaluate_org(org) == (0, 0) and len(await events_of(admin_conn, pid)) == 1  # the same reading again: nothing new
        assert delivery.sent == []
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE product_id = $1", pid)


async def test_only_a_reading_taken_in_the_last_three_days_with_one_before_it_can_raise_an_event(admin_conn, shop, monkeypatch):
    Delivery(monkeypatch)
    org = await shop.org()
    lone, lone_kw = await shop.product(org, 100.0)
    old, old_kw = await shop.product(org, 100.0)
    changed = scaled(market(96), 1.3)
    await shop.reading(lone_kw, changed, days_ago=0)  # nothing before it to compare with
    await shop.reading(old_kw, market(96), days_ago=20)
    await shop.reading(old_kw, changed, days_ago=10)  # a change, but ten days old
    assert await task._evaluate_org(org) == (0, 0)
    assert await admin_conn.fetchval("SELECT count(*) FROM price_events WHERE organization_id = $1", org) == 0


async def test_a_product_gets_at_most_one_event_of_a_kind_a_week(admin_conn, shop, monkeypatch):
    Delivery(monkeypatch)
    org = await shop.org()
    pid, kw = await shop.product(org, None)  # no price: only market moves can be raised
    base = market(96)
    await shop.reading(kw, base, days_ago=14)
    await shop.reading(kw, scaled(base, 1.2), days_ago=1)
    try:
        assert (await task._evaluate_org(org))[0] == 1  # moved up 20%
        await shop.reading(kw, scaled(base, 1.5), days_ago=0)  # moved again, 25% on the last
        assert (await task._evaluate_org(org))[0] == 0  # same kind inside a week: not raised
        await admin_conn.execute("UPDATE price_events SET created_at = now() - interval '8 days' WHERE product_id = $1", pid)
        assert (await task._evaluate_org(org))[0] == 1  # a week later it can be raised again
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE product_id = $1", pid)


async def test_events_go_only_through_the_clients_price_rules_that_want_them_and_are_recorded_either_way(admin_conn, shop, monkeypatch):
    delivery = Delivery(monkeypatch)
    org = await shop.org()
    pid, kw = await shop.product(org, 100.0, name="Premium Cricket Bat")
    base = market(96)
    await shop.reading(kw, base, days_ago=7)
    after = scaled(base, 1.2)
    after[0] = offer(70, "Bolt Cricket")
    await shop.reading(kw, after, days_ago=0)
    await shop.rule(org, {"metric": "price_event", "kinds": ["undercut"], "undercut_pct": 10}, name="Big undercuts")
    await shop.rule(org, {"metric": "price_event", "kinds": ["market_moved"], "market_moved_pct": 50}, name="Huge moves")  # 20% is below its bar
    await shop.rule(org, {"metric": "opportunity", "operator": ">", "threshold": 1}, name="Not a price rule")
    try:
        created, delivered = await task._evaluate_org(org)
        assert (created, delivered) == (2, 1)  # an undercut and a move; only the undercut reaches a rule
        assert [name for name, _ in delivery.sent] == ["Big undercuts"]
        assert delivery.sent[0][1].startswith("Premium Cricket Bat: Bolt Cricket lists a similar product at $70.00, 30% below your $100.00.")
        status = {r["kind"]: (r["notify_status"], r["notified_at"] is not None) for r in await events_of(admin_conn, pid)}
        assert status == {"undercut": ("sent", True), "market_moved": ("skipped", False)}
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE product_id = $1", pid)


async def test_a_failed_delivery_is_recorded_as_failed_and_a_product_on_the_watchlist_is_left_alone(admin_conn, shop, monkeypatch):
    Delivery(monkeypatch, status="failed")
    org = await shop.org()
    pid, kw = await shop.product(org, 100.0)
    watch, watch_kw = await shop.product(org, 100.0, status="watchlist")
    for keyword in (kw, watch_kw):
        await shop.reading(keyword, market(96), days_ago=7)
        await shop.reading(keyword, scaled(market(96), 1.3), days_ago=0)
    await shop.rule(org, {"metric": "price_event"})
    try:
        assert await task._evaluate_org(org) == (1, 0)
        assert [r["notify_status"] for r in await events_of(admin_conn, pid)] == ["failed"]
        assert await events_of(admin_conn, watch) == []
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE organization_id = $1", org)


async def test_the_hourly_job_covers_every_active_organization_and_reports_what_it_did(shop, monkeypatch):
    Delivery(monkeypatch)
    out = await task.evaluate_price_events()
    assert set(out) == {"organizations", "events", "delivered", "failed"} and out["failed"] == 0


# --- the Pricing overview and its CSV ---------------------------------------------------------------------------------------------


def user(org, role="client_admin"):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org, role=role)


async def asorg(org, fn, *args, role="client_admin", **kwargs):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, current_user=user(org, role), db=db, **kwargs)


async def seed_catalogue(shop, org):
    """Five followed products in each state, plus one that is not followed."""
    items = {}
    items["high"] = await shop.product(org, 200.0, name="Gold Bat", sku="SKU-HIGH")  # above the band
    items["low"] = await shop.product(org, 60.0, name="Budget Bat", sku="=SUM(1)")  # below the band, a sku that looks like a formula
    items["typical"] = await shop.product(org, 130.0, name="Mid Bat", sku="SKU-MID")
    items["waiting"] = await shop.product(org, 100.0, name="New Bat")
    items["failed"] = await shop.product(org, 100.0, name="Broken Bat")
    items["thin"] = await shop.product(org, 100.0, name="Thin Bat")
    for key in ("high", "low", "typical"):
        base = market(96)
        base[0] = offer(96, "=HYPERLINK(\"http://evil\")")  # the cheapest seller's name is outside text
        await shop.reading(items[key][1], scaled(base, 0.9), days_ago=30)  # the earlier reading, for the 30-day move
        await shop.reading(items[key][1], base, days_ago=0)
    await shop.reading(items["waiting"][1], [], status="pending")
    await shop.reading(items["failed"][1], [], status="failed", error="DataForSEO said no")
    await shop.reading(items["thin"][1], [offer(100, "A"), offer(120, "B")])
    return items


async def test_the_overview_has_one_row_per_followed_product_in_its_state_sorted_by_the_gap_from_the_typical_price(admin_conn, shop):
    org = await shop.org()
    items = await seed_catalogue(shop, org)
    await shop.product(org, 50.0, name="Unfollowed Bat")
    await admin_conn.execute("DELETE FROM product_price_tracking WHERE product_id = (SELECT id FROM products WHERE name = 'Unfollowed Bat' AND organization_id = $1)", org)
    out = await asorg(org, overview.pricing_overview, position=None, sort="gap")
    assert (out.available, out.country, out.currency, out.tracked, out.not_followed) == (True, "US", "USD", 6, 1)
    by_name = {r.name: r for r in out.rows}
    assert {n: r.state for n, r in by_name.items()} == {"Gold Bat": "ready", "Budget Bat": "ready", "Mid Bat": "ready", "New Bat": "waiting", "Broken Bat": "failed", "Thin Bat": "insufficient"}
    gold, budget, mid = by_name["Gold Bat"], by_name["Budget Bat"], by_name["Mid Bat"]
    assert (gold.position, budget.position, mid.position) == ("high", "low", "typical")
    assert gold.median == pytest.approx(142.0) and gold.index == pytest.approx(200 / 142, abs=0.001) and gold.cheaper_than_pct == 0
    assert gold.offers_used == 24 and gold.sellers == 11 and gold.confidence == "high" and gold.cheapest_price == 96.0
    assert gold.change_30d_pct == pytest.approx(11.1, abs=0.1)  # the earlier reading was 10% lower
    assert by_name["Broken Bat"].message == "DataForSEO said no" and "Reading the market" in by_name["New Bat"].message
    assert by_name["Thin Bat"].message == "Only 2 priced offers found, not enough to compare."
    order = [r.name for r in out.rows]
    assert order[:3] == ["Budget Bat", "Gold Bat", "Mid Bat"]  # furthest from the typical price first; products with no comparison last
    assert (await asorg(org, overview.pricing_overview, position="high", sort="name")).rows[0].name == "Gold Bat"
    assert [r.name for r in (await asorg(org, overview.pricing_overview, position="low", sort="gap")).rows] == ["Budget Bat"]
    assert [r.name for r in (await asorg(org, overview.pricing_overview, position=None, sort="name")).rows][:2] == ["Broken Bat", "Budget Bat"]
    assert items  # (kept so the products and their readings live until here)


async def test_a_client_sees_only_their_own_products_and_a_market_that_is_not_switched_on_says_so(admin_conn, shop):
    mine, theirs = await shop.org(), await shop.org()
    pid, kw = await shop.product(mine, 100.0, name="Mine")
    await shop.product(theirs, 100.0, name="Theirs")
    await shop.reading(kw, market(96))
    assert [r.name for r in (await asorg(mine, overview.pricing_overview, position=None, sort="gap")).rows] == ["Mine"]
    assert [r.name for r in (await asorg(theirs, overview.pricing_overview, position=None, sort="gap")).rows] == ["Theirs"]
    await admin_conn.execute("UPDATE organizations SET country = 'FR' WHERE id = $1", mine)
    out = await asorg(mine, overview.pricing_overview, position=None, sort="gap")
    assert (out.available, out.rows, out.message) == (False, [], "Price comparison isn't available for FR yet.")


async def test_the_csv_has_a_row_per_product_a_byte_order_mark_and_no_cell_that_can_run_as_a_formula(admin_conn, shop):
    org = await shop.org()
    await seed_catalogue(shop, org)
    response = await asorg(org, overview.pricing_overview_csv)
    assert response.media_type == "text/csv; charset=utf-8" and "price-position-" in response.headers["content-disposition"]
    text = response.body.decode("utf-8")
    assert text.startswith("﻿SKU,Product,")
    import csv, io
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert len(rows) == 7 and rows[0][:6] == ["SKU", "Product", "Search phrase", "Your price", "Currency", "Where you sit"]
    by_product = {r[1]: r for r in rows[1:]}
    assert by_product["Gold Bat"][5] == "above the typical range" and by_product["Budget Bat"][5] == "below the typical range"
    assert by_product["Budget Bat"][0] == "'=SUM(1)"  # a SKU that looks like a formula is neutralised
    assert by_product["Gold Bat"][17] == "'=HYPERLINK(\"http://evil\")"  # so is a seller's name
    assert by_product["Broken Bat"][-1] == "DataForSEO said no" and by_product["Gold Bat"][19] == datetime.now(timezone.utc).date().isoformat()
    assert not any(c[:1] in "=+@" for row in rows[1:] for c in row if c)  # no cell starts with a formula character
    assert [r[1] for r in rows[1:4]] == ["Budget Bat", "Gold Bat", "Mid Bat"]


# --- the events list ---------------------------------------------------------------------------------------------------------------


async def test_events_are_listed_newest_first_acknowledged_by_editors_only_and_never_across_clients(admin_conn, shop):
    mine, theirs = await shop.org(), await shop.org()
    pid, _ = await shop.product(mine, 100.0, name="Mine")
    other, _ = await shop.product(theirs, 100.0, name="Theirs")
    ids = {}
    for who, org, product, kind, days in (("old", mine, pid, "market_moved", 2), ("new", mine, pid, "undercut", 0), ("theirs", theirs, other, "undercut", 0), ("ancient", mine, pid, "market_lost", 60)):
        ids[who] = await admin_conn.fetchval(
            "INSERT INTO price_events (organization_id, product_id, kind, reading_id, headline, created_at) VALUES ($1, $2, $3, $4, $5, now() - make_interval(days => $6)) RETURNING id",
            org, product, kind, uuid.uuid4(), f"{who} headline", days)
    try:
        listed = await asorg(mine, overview.list_price_events, include_acknowledged=False)
        assert [e.headline for e in listed] == ["new headline", "old headline"]  # newest first; 60 days old and the other client's are not shown
        assert listed[0].product_name == "Mine" and listed[0].acknowledged is False
        with pytest.raises(HTTPException) as other_client:
            await asorg(mine, overview.acknowledge_price_event, ids["theirs"])
        assert other_client.value.status_code == 404
        await asorg(mine, overview.acknowledge_price_event, ids["new"])
        assert [e.headline for e in await asorg(mine, overview.list_price_events, include_acknowledged=False)] == ["old headline"]
        assert len(await asorg(mine, overview.list_price_events, include_acknowledged=True)) == 2
        assert await admin_conn.fetchval("SELECT acknowledged_at IS NOT NULL FROM price_events WHERE id = $1", ids["theirs"]) is False
        counted = (await asorg(mine, overview.pricing_overview, position=None, sort="gap")).rows
        assert [(r.name, r.new_events) for r in counted] == [("Mine", 1)]  # the one change not yet acknowledged
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE product_id IN ($1, $2)", pid, other)


async def test_only_editors_can_acknowledge_a_change_over_http(admin_conn, shop, asgi_app):
    import httpx
    from tests.test_switches import user_token

    org = await shop.org()
    pid, _ = await shop.product(org, 100.0)
    event = await admin_conn.fetchval("INSERT INTO price_events (organization_id, product_id, kind, reading_id, headline) VALUES ($1, $2, 'undercut', $3, 'h') RETURNING id", org, pid, uuid.uuid4())
    _, viewer = await user_token(admin_conn, org, "viewer")
    _, editor = await user_token(admin_conn, org, "client_manager")
    headers = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.get("/pricing/events", headers=headers(viewer))).status_code == 200  # a viewer can read
            assert (await client.post(f"/pricing/events/{event}/acknowledge", headers=headers(viewer))).status_code == 403
            assert (await client.post(f"/pricing/events/{event}/acknowledge", headers=headers(editor))).status_code == 204
            assert (await client.get("/pricing/events", headers=headers(editor))).json() == []
            assert (await client.get("/pricing/overview.csv", headers=headers(viewer))).headers["content-type"].startswith("text/csv")
            assert (await client.get("/pricing/overview?sort=nonsense", headers=headers(viewer))).status_code == 422
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE product_id = $1", pid)


async def test_a_followed_product_shows_how_many_changes_have_not_been_acknowledged(admin_conn, shop):
    org = await shop.org()
    pid, kw = await shop.product(org, 100.0)
    await shop.reading(kw, market(96))
    for kind in ("undercut", "market_moved"):
        await admin_conn.execute("INSERT INTO price_events (organization_id, product_id, kind, reading_id, headline) VALUES ($1, $2, $3, $4, 'h')", org, pid, kind, uuid.uuid4())
    try:
        (row,) = (await asorg(org, overview.pricing_overview, position=None, sort="gap")).rows
        assert row.new_events == 2
        await admin_conn.execute("UPDATE price_events SET acknowledged_at = now() WHERE product_id = $1 AND kind = 'undercut'", pid)
        (row,) = (await asorg(org, overview.pricing_overview, position=None, sort="gap")).rows
        assert row.new_events == 1
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE product_id = $1", pid)


# --- the Admin -> Monitoring tile ----------------------------------------------------------------------------------------------------


async def test_the_monitoring_tile_counts_the_weeks_searches_phrases_failures_and_cost_and_is_for_platform_admins_only(admin_conn, shop, asgi_app):
    import httpx
    from tests.test_switches import user_token

    org = await shop.org()
    _, admin = await user_token(admin_conn, org, "platform_admin")
    _, client_user = await user_token(admin_conn, org, "client_admin")
    headers = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/admin/jobs/price-data", headers=headers(client_user))).status_code == 403
        before = (await client.get("/admin/jobs/price-data", headers=headers(admin))).json()
        key = f"tile {uuid.uuid4().hex[:8]}"
        for n, (status, days_old) in enumerate((("done", 0), ("done", 1), ("failed", 0), ("done", 10))):
            await admin_conn.execute(
                "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, cost_usd, created_at) VALUES ($1, 2840, 'en', $2, 0.002, now() - make_interval(days => $3))",
                f"{key} {n % 2}", status, days_old)
        try:
            after = (await client.get("/admin/jobs/price-data", headers=headers(admin))).json()
        finally:
            await admin_conn.execute("DELETE FROM merchant_search_prices WHERE keyword LIKE $1", f"{key}%")
    assert after["searches_7d"] - before["searches_7d"] == 3 and after["failed_7d"] - before["failed_7d"] == 1  # the 10-day-old row is outside the week
    assert after["phrases_7d"] - before["phrases_7d"] == 2 and round(after["cost_7d_usd"] - before["cost_7d_usd"], 4) == 0.006
    assert after["searches_today"] - before["searches_today"] == 2 and after["daily_cap"] > 0 and isinstance(after["enabled"], bool)
