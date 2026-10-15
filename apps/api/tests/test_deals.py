"""Competitor discounts for the Deals page (app/deals.py, app/routers/deals.py, the price-event kind competitor_discount): which offers
count as a deal on Google Shopping and Amazon, what the client is told to do, and that a new markdown becomes one alert."""

import json
import uuid
from datetime import date, timedelta

import pytest

from app import deals as dl
from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import deals as deals_router
from app.tasks import price_events as events_task


def offer(price, seller="Best Buy", listing="L1", was=None, title="MagSafe charger", currency="USD"):
    return {"title": title, "price": float(price), "currency": currency, "seller": seller, "listing_id": listing, "url": None, "was_price": was}


def filler(n=6):
    return [offer(30 + i, seller=f"Shop{i}", listing=f"F{i}") for i in range(n)]


# --- Google Shopping ---------------------------------------------------------------------------------------------------------------


def test_a_was_price_at_least_five_percent_higher_is_a_markdown_and_a_smaller_one_is_not():
    found = dl.google_discounts(None, filler() + [offer(33.99, was=40), offer(34, seller="Target", listing="L2", was=35)])
    assert [(d["seller"], d["kind"], d["pct"], d["was_price"], d["lasting"]) for d in found] == [("Best Buy", "marked_down", 15.0, 40.0, False)]


def test_a_cut_of_ten_percent_since_the_last_reading_counts_for_the_same_listing_and_seller_only():
    previous = filler() + [offer(40, listing="L1"), offer(40, seller="Target", listing="L2"), offer(40, seller="REI", listing="L3")]
    latest = filler() + [offer(36, listing="L1"), offer(36.5, seller="Target", listing="L2"), offer(30, seller="Walmart", listing="L3")]
    found = dl.google_discounts(previous, latest)
    assert [(d["seller"], d["kind"], d["pct"], d["was_price"]) for d in found] == [("Best Buy", "price_cut", 10.0, 40.0)]  # Target 8.75%, Walmart new


def test_an_accessory_priced_far_below_the_market_is_not_a_deal():
    assert dl.google_discounts(None, filler() + [offer(5, was=12, title="Charger cable")]) == []


def test_a_markdown_already_there_at_the_last_reading_is_lasting():
    already_marked = dl.google_discounts(filler() + [offer(34, was=40)], filler() + [offer(33.99, was=40)])
    already_low = dl.google_discounts(filler() + [offer(33.99)], filler() + [offer(33.99, was=40)])
    new = dl.google_discounts(filler() + [offer(40)], filler() + [offer(33.99, was=40)])
    assert [d["lasting"] for d in already_marked + already_low + new] == [True, True, False]


def test_one_deal_per_listing_and_seller_the_deepest_and_the_deepest_listing_first():
    found = dl.google_discounts(None, filler() + [offer(30, was=40), offer(36, was=40), offer(35, seller="Target", listing="L2", was=50)])
    assert [(d["seller"], d["pct"]) for d in found] == [("Target", 30.0), ("Best Buy", 25.0)]


# --- Amazon ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("label,expected", [
    ("You pay $109.99 with coupon (some sizes/colors)", ("coupon", 21.4, 109.99)),
    ("Save 7%", ("save", 7.0, 130.19)),
    ("Save $14.00 with coupon", ("save", 10.0, 125.99)),
    ("Exclusive Prime price", ("prime", None, None)),
    ("Limited time deal", ("deal", None, None)),
    ("Climate Pledge Friendly", None),
    ("You pay $150.00 with coupon", None),  # not below the price
    ("Save 0%", None),
])
def test_amazon_deal_labels(label, expected):
    assert dl.read_label(label, 139.99) == expected


def listing(asin, price, labels=(), title=None):
    return {"asin": asin, "title": title or f"Desk {asin}", "price": price, "special_offers": list(labels)}


def market_rows():
    return [listing(f"F{i}", 120 + i) for i in range(6)]


def test_an_amazon_listing_takes_its_deepest_label_and_a_ten_percent_cut_counts_without_one():
    latest = market_rows() + [listing("A2", 117), listing("A1", 139.99, ["Exclusive Prime price", "You pay $109.99 with coupon"]), listing("A3", 125)]
    previous = market_rows() + [listing("A2", 130), listing("A3", 130)]
    found = dl.amazon_deals(previous, latest)
    assert [(d["url"][-2:], d["kind"], d["pct"], d["deal_price"], d["was_price"], d["label"]) for d in found] == [
        ("A1", "coupon", 21.4, 109.99, None, "You pay $109.99 with coupon"), ("A2", "price_cut", 10.0, 117.0, 130.0, None)]  # A3 only 3.8%


def test_amazon_leaves_out_the_clients_own_listing_unpriced_rows_outliers_and_marks_a_repeat_deal_lasting():
    latest = market_rows() + [listing("OWN", 120, ["Save 10%"]), listing("NP", None, ["Save 10%"]), listing("CBL", 9, ["Save 10%"]),
                              listing("A1", 125, ["Save 12%"])]
    found = dl.amazon_deals(market_rows() + [listing("A1", 125, ["Limited time deal"])], latest, {"OWN"})
    assert [(d["url"][-2:], d["lasting"]) for d in found] == [("A1", True)]


# --- what to do, and the alert -----------------------------------------------------------------------------------------------------


def deal(**over):
    return {"kind": "marked_down", "seller": "Target", "price": 33.99, "deal_price": 33.99, "currency": "USD", "lasting": False, **over}


def test_the_action_line_is_about_the_lowest_deal_price_not_the_deepest_percentage():
    pricey, cheap = deal(seller="Zeera", price=59.99, deal_price=59.99), deal(seller="Target", price=17.99, deal_price=17.99)
    assert dl.action([pricey, cheap], 45, "USD").startswith("Target at $17.99 is new since the last check")
    assert dl.action([pricey], 45, "USD") == "Your price ($45.00) is at or below every deal here: nothing to change."
    assert dl.action([deal()], 33.99, "USD").startswith("Your price ($33.99) is at or below")
    coupon = deal(kind="coupon", seller=None, price=36, deal_price=27)
    assert dl.action([coupon, deal(price=30, deal_price=30)], 40, "USD").startswith("An Amazon listing at $27.00 looks like a short promotion")
    assert dl.action([deal(kind="prime", seller=None, price=31, deal_price=None)], 40, "USD").startswith("An Amazon listing at $31.00 looks like a short promotion")


def test_the_action_line_kinds_and_currencies():
    assert dl.action([deal(lasting=True)], 40, "USD").startswith("Target at $33.99 was discounted at two checks in a row")
    assert dl.action([deal()], None, "USD").startswith("Target at $33.99 is new since the last check")  # no price of their own
    assert dl.action([deal()], 30, "GBP").startswith("Target at $33.99 is new")  # their price is in another currency: not compared
    gbp, usd = deal(currency="GBP", price=20, deal_price=20), deal(price=25, deal_price=25)
    assert dl.action([gbp, usd], 30, "USD").startswith("Target at $25.00")  # the deal in their own currency is the one compared


def test_the_alert_names_the_deepest_new_discount_and_a_lasting_one_raises_nothing():
    previous = filler() + [offer(40), offer(30, seller="Target", listing="L2", was=50)]
    latest = filler() + [offer(33.99, was=40), offer(30, seller="Target", listing="L2", was=50)]
    [event] = dl.discount_event(previous, latest)  # Target's 40% was there last time; Best Buy's 15% is new
    assert event["kind"] == "competitor_discount"
    assert event["headline"] == "Best Buy marked down “MagSafe charger” 15%: $33.99, was $40.00."
    assert event["details"]["seller"] == "Best Buy" and event["details"]["pct"] == 15.0
    assert dl.discount_event(latest, latest) == []
    cut = dl.discount_event(filler() + [offer(40)], filler() + [offer(30)])[0]
    assert cut["headline"] == "Best Buy cut “MagSafe charger” 25%: $30.00, was $40.00."


# --- with the database -------------------------------------------------------------------------------------------------------------


@pytest.fixture
async def shop(admin_conn, make_org):
    """A client with one followed product (two Google Shopping readings) whose phrase also has two Amazon snapshots, and one product with
    nothing on a deal; removes what the test made in the shared tables."""
    tag = uuid.uuid4().hex[:6]
    phrase, quiet = f"magsafe charger {tag}", f"desk lamp {tag}"
    org = await make_org()
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, price, external_id, attributes) "
        "VALUES ($1, 'Charger', 'manual', 'active', 39.99, $2, $3::jsonb) RETURNING id", org, f"OWN{tag}", json.dumps({"search_query": [phrase]}))
    for name in ("Lamp", "Lamp shade"):  # two products, one phrase
        await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, price, attributes) VALUES ($1, $2, 'manual', 'active', 20, $3::jsonb)",
                                 org, name, json.dumps({"search_query": [quiet]}))
    await admin_conn.execute(
        "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')",
        pid, org, phrase)
    readings = []
    for days_ago, offers in ((7, filler() + [offer(40), offer(50, seller="Target", listing="L2")]),
                             (0, filler() + [offer(33.99, was=40), offer(40, seller="Target", listing="L2")])):
        readings.append(await admin_conn.fetchval(
            "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, currency, offers, offers_count, captured_at) "
            "VALUES ($1, 2840, 'en', 'done', 'USD', $2::jsonb, 7, now() - make_interval(days => $3)) RETURNING id", phrase, json.dumps(offers), days_ago))
    today = date.today()
    for day, asin, price, labels in [(today - timedelta(days=7), f"A{tag}", 36, []), (today, f"A{tag}", 36, ["You pay $27 with coupon"]),
                                     (today, f"OWN{tag}", 36, ["Save 50%"]), (today, f"B{tag}", 35, [])] + \
                                    [(today, f"F{i}{tag}", 30 + i, []) for i in range(6)] + [(today, f"L{tag}", 20, [])]:
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, price, title, special_offers) VALUES ($1, $2, $3, $4, $5, $6)",
                                 day, quiet if asin == f"L{tag}" else phrase, asin, price, f"Listing {asin}", labels)
    yield type("S", (), {"org": org, "pid": pid, "tag": tag, "latest": readings[1]})
    await admin_conn.execute("DELETE FROM price_events WHERE reading_id = ANY($1)", readings)
    await admin_conn.execute("DELETE FROM merchant_search_prices WHERE keyword = $1", phrase)
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", [phrase, quiet])


async def test_the_deals_page_lists_each_product_with_its_competitor_deals_deepest_first_and_what_to_do(shop):
    async with fresh_worker_session() as db:
        await set_tenant(db, shop.org)
        out = await deals_router.deals(CurrentUser(user_id=uuid.uuid4(), organization_id=shop.org, role="client_admin"), db)
    assert (out.currency, out.followed, out.amazon_checked) == ("USD", 1, 3)  # products checked on Amazon, not phrases
    [product] = out.products  # the lamps have Amazon results but no deal
    assert (product.name, product.own_price) == ("Charger", 39.99)
    assert [(d.source, d.kind, d.pct, d.seller) for d in product.deals] == [
        ("amazon", "coupon", 25.0, None), ("google_shopping", "price_cut", 20.0, "Target"), ("google_shopping", "marked_down", 15.0, "Best Buy")]  # the cut needs last week's reading
    assert all(f"OWN{shop.tag}" not in (d.url or "") for d in product.deals)  # their own Amazon listing is not a competitor
    assert product.deals[0].seen_on == date.today() and product.deals[0].url == f"https://www.amazon.com/dp/A{shop.tag}"
    assert product.action.startswith("An Amazon listing at $27.00 looks like a short promotion")


async def test_a_new_competitor_markdown_is_one_alert_per_reading(shop, admin_conn, monkeypatch):
    async def no_delivery(db, rule, message):
        return "sent", ""

    monkeypatch.setattr(events_task, "_attempt_channel_delivery", no_delivery)
    assert (await events_task._evaluate_org(shop.org))[0] >= 1
    row = await admin_conn.fetchrow("SELECT headline, reading_id FROM price_events WHERE organization_id = $1 AND kind = 'competitor_discount'", shop.org)
    assert row["reading_id"] == shop.latest and row["headline"] == "Target cut “MagSafe charger” 20%: $40.00, was $50.00."  # the deepest new one
    assert (await events_task._evaluate_org(shop.org))[0] == 0  # the same reading: not again
