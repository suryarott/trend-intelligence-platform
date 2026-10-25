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


def test_variants_from_one_seller_with_one_title_and_no_listing_id_are_not_read_as_a_cut():
    variants = [offer(40, listing=None, title="Yoga mat"), offer(30, listing=None, title="Yoga mat")]
    assert dl.google_discounts(filler() + variants, filler() + variants) == []
    assert dl.google_discounts(filler() + variants, filler() + [offer(30, listing=None, title="Yoga mat")]) == []  # ambiguous before
    assert dl.google_discounts(filler() + [offer(40, listing=None, title="Yoga mat")], filler() + variants) == []  # ambiguous now
    single = dl.google_discounts(filler() + [offer(40, listing=None, title="Yoga mat")], filler() + [offer(30, listing=None, title="Yoga mat")])
    assert [(d["kind"], d["pct"]) for d in single] == [("price_cut", 25.0)]  # one offer each time: a real cut
    marked = dl.google_discounts(None, filler() + [offer(30, listing=None, title="Yoga mat", was=40), offer(35, listing=None, title="Yoga mat")])
    assert [(d["kind"], d["price"]) for d in marked] == [("marked_down", 30.0)]  # a markdown reads only its own offer


def test_a_markdown_already_there_at_the_last_reading_is_lasting():
    already_marked = dl.google_discounts(filler() + [offer(34, was=40)], filler() + [offer(33.99, was=40)])
    already_low = dl.google_discounts(filler() + [offer(33.99)], filler() + [offer(33.99, was=40)])
    new = dl.google_discounts(filler() + [offer(40)], filler() + [offer(33.99, was=40)])
    assert [d["lasting"] for d in already_marked + already_low + new] == [True, True, False]


def test_one_deal_per_listing_and_seller_the_deepest_and_the_deepest_listing_first():
    found = dl.google_discounts(None, filler() + [offer(30, was=40), offer(36, was=40), offer(35, seller="Target", listing="L2", was=50)])
    assert [(d["seller"], d["pct"]) for d in found] == [("Target", 30.0), ("Best Buy", 25.0)]


def test_each_deal_carries_its_image_link():
    [g] = dl.google_discounts(None, filler() + [{**offer(33.99, was=40), "image_url": "https://img/g.jpg"}])
    [a] = dl.amazon_deals([], market_rows() + [{**listing("A1", 125, ["Save 10% with coupon"]), "image_url": "https://img/a.jpg"}])
    [c] = dl.chart_deals(chart(("C", 8, 12, 34.0, 40.0)), {})
    assert (g["image_url"], a["image_url"], c["image_url"]) == ("https://img/g.jpg", "https://img/a.jpg", None)


# --- Amazon ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("label,expected", [
    ("You pay $109.99 with coupon (some sizes/colors)", ("coupon", 21.4, 109.99)),
    ("Save 7%", ("save", 7.0, 139.99)),  # may already be in the shown price: not taken off again
    ("Save 7% with coupon", ("save", 7.0, 130.19)),
    ("Save $14.00", ("save", 9.1, 139.99)),  # 14 off 153.99
    ("Save $14.00 with coupon", ("save", 10.0, 125.99)),
    ("Exclusive Prime price", ("prime", None, None)),
    ("Limited time deal", ("deal", None, None)),
    ("Climate Pledge Friendly", None),
    ("You pay $150.00 with coupon", None),  # not below the price
    ("Save 0%", None),
    ("You pay ₹109.99 with coupon", ("coupon", 21.4, 109.99)),  # amazon.in
    ("Save Rs. 14 with coupon", ("save", 10.0, 125.99)),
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


def test_the_alert_names_the_new_discount_with_the_lowest_price_not_the_deepest():
    latest = filler() + [offer(59.99, seller="Zeera", listing="Z", was=160), offer(33.99, was=40)]
    [event] = dl.discount_event(filler() + [offer(70, seller="Zeera", listing="Z"), offer(40)], latest)  # both new
    assert event["details"]["seller"] == "Best Buy"


def test_the_key_deal_is_the_lowest_price_in_the_clients_currency():
    deals = [{"deal_price": 30, "price": 30, "currency": "GBP"}, {"deal_price": None, "price": 35, "currency": "USD"}, {"deal_price": 40, "price": 50, "currency": "USD"}]
    assert dl.key_deal(deals, "USD")["price"] == 35 and dl.key_deal(deals)["price"] == 30 and dl.key_deal(deals, "EUR")["price"] == 30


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


# --- outside the catalogue: deals with demand behind them --------------------------------------------------------------------------


def idea_row(asin, price, labels=(), bought=None, best_seller=False):
    return {**listing(asin, price, labels), "bought_past_month": bought, "best_seller": best_seller}


def test_a_market_idea_deal_counts_only_with_demand_behind_it():
    previous = market_rows() + [idea_row("UP", 125, bought=500), idea_row("FLAT", 125, bought=500)]
    latest = market_rows() + [idea_row("UP", 125, ["Save 10%"], bought=600), idea_row("FLAT", 125, ["Save 10%"], bought=500),
                              idea_row("BIG", 125, ["Save 15%"], bought=1000), idea_row("BADGE", 125, ["Save 12%"], best_seller=True),
                              idea_row("OWN", 125, ["Save 30%"], bought=5000)]
    found = dl.idea_deals("air fryer", previous, latest, {"OWN"})
    assert [(d["asin"], d["demand"], d["rising"]) for d in found] == [
        ("BIG", "1,000+ bought last month", False), ("BADGE", "Amazon best seller", False), ("UP", "600+ bought last month, up from 500", True)]
    assert found[0]["where"] == "Amazon results for “air fryer”"  # FLAT: on a deal, but 500 a month and not rising


def chart(*items, label="Kitchen & Dining"):
    from app.bestsellers import BestSellerOut, ChartOut

    return ChartOut(industry="Home", label=label, list_key="kitchen", captured_on=date(2026, 10, 15), previous_on=date(2026, 10, 8), items=[
        BestSellerOut(rank=r, previous_rank=None if change is None else r + change, change=change, new_on_chart=change is None, previous_price=prev,
                      asin=a, title=f"Item {a}", price=price, rating=None, reviews=None, url=f"https://www.amazon.com/dp/{a}")
        for a, r, change, price, prev in items])


def test_a_best_seller_counts_when_it_climbs_or_is_new_and_is_cheaper_or_on_a_deal_label():
    c = chart(("CUT", 8, 12, 34.0, 40.0),  # climbed 12 and 15% cheaper
              ("SLOW", 3, 2, 30.0, 40.0),  # cheaper, but climbed only 2
              ("NOCUT", 9, 7, 39.0, 40.0),  # climbed, only 2.5% cheaper, no label
              ("NEW", 20, None, 25.0, None),  # new on the chart, with a coupon
              ("LABEL", 5, 6, 40.0, 40.0),  # climbed, same price, on a label
              ("OWN", 1, 9, 10.0, 40.0))
    found = dl.chart_deals(c, {"NEW": ["You pay $20 with coupon"], "LABEL": ["Save 5%"], "CUT": ["Save 5%"]}, {"OWN"})
    assert [(d["asin"], d["kind"], d["pct"], d["demand"]) for d in found] == [
        ("CUT", "price_cut", 15.0, "Up 12 places to #8 on the Kitchen & Dining chart"),  # the 15% cut beats the 5% label
        ("NEW", "coupon", 20.0, "New on the Kitchen & Dining chart at #20"),
        ("LABEL", "save", 5.0, "Up 6 places to #5 on the Kitchen & Dining chart")]
    assert found[0]["was_price"] == 40.0 and found[0]["where"] == "Kitchen & Dining Best Sellers" and all(d["rising"] for d in found)


def test_a_label_deeper_than_the_cut_wins():
    [found] = dl.chart_deals(chart(("A", 8, 12, 34.0, 40.0)), {"A": ["Save 30%", "Save 20%"]})  # and the deepest of its labels
    assert (found["kind"], found["pct"], found["was_price"]) == ("save", 30.0, None)


def test_an_idea_is_grouped_under_the_first_of_the_clients_industries_that_lists_it(monkeypatch):
    monkeypatch.setattr(dl, "INDUSTRY_IDEAS", {"Gym": [("Protein powder", "fitness_wellness", "")], "Supplements": [("Protein powder", "fitness_wellness", ""),
                                                                                                                       ("Collagen", "fitness_wellness", "")]})
    assert dl.idea_industry("Protein powder", ["Supplements", "Gym"]) == "Supplements"  # the client's order, not the dictionary's
    assert dl.idea_industry("Protein powder", ["Gym", "Supplements"]) == "Gym"
    assert dl.idea_industry("Collagen", ["Gym"]) is None  # an idea of an industry they no longer chose
    assert dl.idea_industry("Protein powder", []) is None


def test_outside_deals_rising_first_then_deepest_one_per_product_and_capped():
    deals = [{"asin": "A", "rising": False, "pct": 50}, {"asin": "B", "rising": True, "pct": 5}, {"asin": "C", "rising": True, "pct": 20},
             {"asin": "B", "rising": True, "pct": 30}, {"asin": "D", "rising": False, "pct": None}]
    assert [(d["asin"], d["pct"]) for d in dl.rank_outside(deals)] == [("B", 30), ("C", 20), ("A", 50), ("D", None)]
    assert len(dl.rank_outside([{"asin": str(i), "rising": True, "pct": i} for i in range(40)])) == 30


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
    idea, other_idea, industry, key = f"air fryer {tag}", f"secret idea {tag}", f"Kitchen {tag}", f"kitchen-{tag}"
    await admin_conn.execute("UPDATE organizations SET industries = $2 WHERE id = $1", org, [industry])
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Unsearched idea', 'manual', 'watchlist', $2::jsonb)",
                             org, json.dumps({"search_query": [f"unsearched idea {tag}"]}))
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Air fryer idea', 'manual', 'watchlist', $2::jsonb)",
                             org, json.dumps({"search_query": [idea]}))
    other = await make_org()
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Their idea', 'manual', 'watchlist', $2::jsonb)",
                             other, json.dumps({"search_query": [other_idea]}))
    for ph in (idea, other_idea):
        for day, bought, labels in ((today - timedelta(days=7), 500, []), (today, 2000, ["Save 20%"])):
            await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, price, title, special_offers, bought_past_month) "
                                     "VALUES ($1, $2, $3, 50, $4, $5, $6)", day, ph, f"I{ph[:3].upper()}{tag}", f"Fryer {ph}", labels, bought)
            for i in range(4):
                await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, price, title) VALUES ($1, $2, $3, $4, 'Other fryer')",
                                         day, ph, f"X{i}{ph[:3].upper()}{tag}", 45 + i)
    for chart_key, label, chart_industry, asin, rank_then, rank_now, price_then, price_now in (
            (key, "Kitchen", industry, f"C{tag}", 20, 4, 40, 30),  # climbed 16 and 25% cheaper
            (key, "Kitchen", industry, f"S{tag}", 30, 10, 40, 40),  # climbed, same price; its deal label is an old one
            (f"toys-{tag}", "Toys", f"Toys {tag}", f"T{tag}", 20, 4, 40, 30)):  # the same story in an industry the client did not choose
        for day, rank, price in ((today - timedelta(days=7), rank_then, price_then), (today, rank_now, price_now)):
            await admin_conn.execute("INSERT INTO amazon_bestseller_snapshots (captured_on, marketplace, list_key, list_label, industry, rank, asin, title, price) "
                                     "VALUES ($1, 'com', $2, $3, $4, $5, $6, 'Chart item', $7)", day, chart_key, label, chart_industry, rank, asin, price)
    for day, labels in ((today - timedelta(days=7), ["Save 30%"]), (today, [])):  # S's newest Amazon result has no deal any more
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, price, title, special_offers) VALUES ($1, $2, $3, 40, 'Chart item', $4)",
                                 day, f"elsewhere {tag}", f"S{tag}", labels)
    for day, rank in ((today - timedelta(days=7), 40), (today, 12)):
        await admin_conn.execute("INSERT INTO amazon_bestseller_snapshots (captured_on, marketplace, list_key, list_label, industry, rank, asin, title, price) "
                                 "VALUES ($1, 'com', $2, 'Kitchen', $3, $4, $5, 'Chart item', 40)", day, key, industry, rank, f"D{tag}")
    for phrase, labels in ((f"elsewhere {tag}", []), (f"zz elsewhere {tag}", ["Save 15% with coupon"])):  # D: two results on its newest day
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, price, title, special_offers) VALUES ($1, $2, $3, 40, 'Chart item', $4)",
                                 today, phrase, f"D{tag}", labels)
    yield type("S", (), {"org": org, "pid": pid, "tag": tag, "latest": readings[1]})
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", [idea, other_idea, f"elsewhere {tag}", f"zz elsewhere {tag}"])
    await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE list_key = ANY($1)", [key, f"toys-{tag}"])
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



async def test_outside_the_catalogue_lists_the_clients_own_idea_and_chart_deals_with_their_demand_and_no_one_elses(shop):
    async with fresh_worker_session() as db:
        await set_tenant(db, shop.org)
        out = await deals_router.deals(CurrentUser(user_id=uuid.uuid4(), organization_id=shop.org, role="client_admin"), db)
    assert (out.ideas_checked, out.charts_checked) == (1, 1)  # the unsearched idea has no Amazon results yet
    assert [(d.source, d.kind, d.pct, d.demand, d.rising) for d in out.outside] == [
        ("best_sellers", "price_cut", 25.0, "Up 16 places to #4 on the Kitchen chart", True),
        ("amazon", "save", 20.0, "2,000+ bought last month, up from 500", True),
        ("best_sellers", "save", 15.0, "Up 28 places to #12 on the Kitchen chart", True)]  # D: the labelled one of its two newest results
    assert out.outside[1].where == f"Amazon results for “air fryer {shop.tag}”"
    assert all("secret idea" not in d.where for d in out.outside)  # another client's market idea is never read
    assert {d.asin for d in out.outside} == {f"C{shop.tag}", f"IAIR{shop.tag}", f"D{shop.tag}"}  # not the Toys chart (not their industry), not S (its deal is over)


async def test_each_outside_deal_carries_its_industry_from_the_chart_or_the_market_idea(shop, monkeypatch):
    kitchen = f"Kitchen {shop.tag}"

    async def categories():
        async with fresh_worker_session() as db:
            await set_tenant(db, shop.org)
            out = await deals_router.deals(CurrentUser(user_id=uuid.uuid4(), organization_id=shop.org, role="client_admin"), db)
        return {d.asin: d.category for d in out.outside}

    monkeypatch.setattr(dl, "INDUSTRY_IDEAS", {kitchen: [("Air fryer idea", "home", "")]})
    assert await categories() == {f"C{shop.tag}": kitchen, f"IAIR{shop.tag}": kitchen, f"D{shop.tag}": kitchen}
    monkeypatch.setattr(dl, "INDUSTRY_IDEAS", {})  # the idea is in none of their industries: no category, the charts keep theirs
    assert await categories() == {f"C{shop.tag}": kitchen, f"IAIR{shop.tag}": None, f"D{shop.tag}": kitchen}


async def test_the_deal_the_advice_names_is_on_the_card_even_when_five_deeper_ones_are_priced_higher(shop, admin_conn):
    deeper = [offer(60, seller=f"Shop{i}", listing=f"D{i}", was=200) for i in range(6)]  # 70% off, but $60
    cheap = offer(26, seller="Target", listing="T", was=31)  # 16% off, the lowest price (below the Amazon coupon at $27)
    await admin_conn.execute("UPDATE merchant_search_prices SET offers = $2::jsonb WHERE id = $1", shop.latest, json.dumps(filler() + deeper + [cheap]))
    async with fresh_worker_session() as db:
        await set_tenant(db, shop.org)
        out = await deals_router.deals(CurrentUser(user_id=uuid.uuid4(), organization_id=shop.org, role="client_admin"), db)
    [product] = out.products
    assert len(product.deals) == 5 and product.deals[-1].seller == "Target"
    assert product.action.startswith("Target at $26.00")


async def test_two_products_following_one_phrase_each_get_only_their_own_deals(shop, admin_conn):
    keyword = await admin_conn.fetchval("SELECT keyword FROM product_price_tracking WHERE product_id = $1", shop.pid)
    second = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, price, attributes) VALUES ($1, 'Charger two', 'manual', 'active', 39.99, $2::jsonb) RETURNING id",
        shop.org, json.dumps({"search_query": [f"no amazon results {shop.tag}"]}))
    await admin_conn.execute(
        "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')",
        second, shop.org, keyword)
    async with fresh_worker_session() as db:
        await set_tenant(db, shop.org)
        out = await deals_router.deals(CurrentUser(user_id=uuid.uuid4(), organization_id=shop.org, role="client_admin"), db)
    sources = {p.name: sorted(d.source for d in p.deals) for p in out.products}
    assert sources == {"Charger": ["amazon", "google_shopping", "google_shopping"], "Charger two": ["google_shopping", "google_shopping"]}


async def test_a_new_competitor_markdown_is_one_alert_per_reading(shop, admin_conn, monkeypatch):
    async def no_delivery(db, rule, message):
        return "sent", ""

    monkeypatch.setattr(events_task, "_attempt_channel_delivery", no_delivery)
    assert (await events_task._evaluate_org(shop.org))[0] >= 1
    row = await admin_conn.fetchrow("SELECT headline, reading_id FROM price_events WHERE organization_id = $1 AND kind = 'competitor_discount'", shop.org)
    assert row["reading_id"] == shop.latest and row["headline"] == "Best Buy marked down “MagSafe charger” 15%: $33.99, was $40.00."  # the lowest price
    assert (await events_task._evaluate_org(shop.org))[0] == 0  # the same reading: not again
