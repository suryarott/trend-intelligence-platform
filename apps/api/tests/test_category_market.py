"""Market analysis of a department (app/category_market.py, /market-discovery/charts/market): each marketplace's best-selling list in the
server's market side by side (Amazon's chart and the other sites' own best-selling order), price band, discounts, ratings, turnover, and
plain findings. Both markets: the other market's rows never show."""

import random
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest

from app import category_charts, category_market
from app.category_charts import build_categories
from app.category_market import build_market, discount_pct, summarize
from app.pricing_markets import MARKETS
from tests.test_switches import user_token

NEW, WEEK_AGO = date(2026, 12, 5), date(2026, 11, 28)


def row(marketplace, pid, rank, day, price, mrp=None, reviews=100, rating="4.2", currency="INR"):
    return {"marketplace": marketplace, "captured_on": day, "rank": rank, "product_id": pid, "title": f"Product {pid}", "price": Decimal(price),
            "mrp": Decimal(mrp) if mrp else None, "currency": currency, "rating": Decimal(rating), "rating_count": reviews,
            "url": f"https://x.test/{pid}", "image_url": None}


# --- the analysis (no database) --------------------------------------------------------------------------------------------------


def test_a_sites_list_gives_its_price_band_discounts_ratings_and_newcomers():
    rows = [row("flipkart", "A", 1, NEW, "100", "200", reviews=500), row("flipkart", "B", 2, NEW, "300", None, reviews=100),
            row("flipkart", "C", 3, NEW, "500", "600", reviews=50), row("flipkart", "D", 4, NEW, "700", "700", reviews=10),
            row("flipkart", "A", 4, WEEK_AGO, "120"), row("flipkart", "Z", 1, WEEK_AGO, "99")]
    s = summarize("flipkart", rows, NEW, WEEK_AGO)
    assert (s.name, s.products, s.currency) == ("Flipkart", 4, "INR")
    assert (s.price_low, s.price_median, s.price_high) == (300.0, 400.0, 700.0)
    assert (s.rating_median, s.ratings_median) == (4.2, 75)
    assert (s.discounted_share, s.discount_median_pct) == (0.5, 33.4)  # A 50% off, C 16.7% off; D's MRP is its price
    assert s.new_entrants == 3  # B, C and D were not on the list a week ago
    assert (s.items[0].rank_change, s.items[0].mrp) == (3, 200.0)


def test_without_an_older_reading_there_are_no_newcomers_and_without_mrps_no_discount_figure():
    s = summarize("target", [row("target", "A", 1, NEW, "19.99", currency="USD")], NEW, None)
    assert (s.new_entrants, s.discounted_share, s.discount_median_pct, s.items[0].new_on_chart) == (None, None, None, False)


@pytest.mark.parametrize(("price", "mrp", "pct"), [(50, 100, 50.0), (100, 100, None), (100, None, None), (None, 100, None)])
def test_a_discount_needs_a_higher_mrp(price, mrp, pct):
    assert discount_pct(price, mrp) == pct


def test_findings_compare_each_site_with_amazon_and_name_the_deepest_discounting_and_the_highest_bar():
    rows = [row("amazon", "B01", 1, NEW, "1000", reviews=9000, rating="4.4"), row("amazon", "B02", 2, NEW, "1000", reviews=8000),
            row("flipkart", "F1", 1, NEW, "500", "1000", reviews=300), row("myntra", "M1", 1, NEW, "950", "1000", reviews=40)]
    market = build_market("kitchen", "Home & Kitchen", rows, {"flipkart": [NEW], "amazon": [NEW], "myntra": [NEW]})
    assert [s.marketplace for s in market.sites] == ["amazon", "flipkart", "myntra"]
    assert market.findings == [
        "Flipkart's best sellers sell at a median ₹500, 50% below Amazon's ₹1,000.",
        "Myntra and Amazon sell their best sellers in the same price band (median ₹950 against ₹1,000).",
        "Flipkart discounts the most: 100% of its best sellers are below MRP, by a median 50%.",
        "The bar to compete is highest on Amazon: its best sellers have a median 8,500 ratings at 4.3★.",
    ]


def test_a_department_only_another_site_lists_is_still_a_category():
    cats = build_categories([], "US", [{"query": "headphones", "marketplace": "bestbuy", "latest_on": NEW},
                                       {"query": "kitchen", "marketplace": "target", "latest_on": NEW},
                                       {"query": "../x", "marketplace": "target", "latest_on": NEW}])
    assert [(c.path, c.label, c.sites, c.has_best_sellers) for c in cats] == [
        ("headphones", "Headphones", ["bestbuy"], False), ("kitchen", "Kitchen & Dining", ["target"], False)]


# --- the endpoint (database) -----------------------------------------------------------------------------------------------------


@pytest.fixture
async def department(admin_conn):
    """A department code no other test uses, and its rows removed afterwards."""
    path = f"kitchen/{random.randint(10**8, 10**9)}"
    yield path
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = $1 OR query = $2", path, f"bestsellers/{path}")


async def add(admin_conn, marketplace, country, query, pid, rank, days_ago, price, mrp=None):
    await admin_conn.execute(
        "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, mrp,"
        " currency, rating, rating_count, url, source) VALUES ($1, $2, current_date - $3::int, 'bestseller', $4, $5, $6, $7, $8, $9, $10,"
        " 4.1, 200, $11, 'scraper')",
        marketplace, country, days_ago, query, rank, pid, f"Item {pid}", price, mrp, {"US": "USD", "IN": "INR"}[country], f"https://x.test/{pid}")


def headers(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(("country", "site"), [("US", "target"), ("IN", "flipkart")])
async def test_a_client_sees_every_sites_best_sellers_of_a_department_in_its_market(
        admin_conn, make_org, asgi_app, department, monkeypatch, country, site):
    monkeypatch.setattr(category_market, "HOME", MARKETS[country])
    monkeypatch.setattr(category_charts, "HOME", MARKETS[country])
    other = "IN" if country == "US" else "US"
    await add(admin_conn, "amazon", country, f"bestsellers/{department}", "B0000000AA", 1, 0, 400)
    await add(admin_conn, site, country, department, "S1", 1, 0, 200, 400)
    await add(admin_conn, site, country, department, "S2", 2, 0, 300)
    await add(admin_conn, site, country, department, "S1", 5, 7, 220, 400)
    await add(admin_conn, site, country, department, "S2", 1, 3, 300)  # too recent to compare against
    await add(admin_conn, site, other, department, "X1", 1, 0, 10)  # the other market's list
    _, token = await user_token(admin_conn, await make_org(), "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        listed = (await client.get("/market-discovery/charts", headers=headers(token))).json()
        (mine,) = [c for c in listed if c["path"] == department]
        assert mine["sites"] == [site]

        response = await client.get("/market-discovery/charts/market", params={"category": department}, headers=headers(token))
        assert response.status_code == 200
        amazon, other_site = response.json()["sites"]
        assert (amazon["marketplace"], amazon["products"], amazon["previous_on"]) == ("amazon", 1, None)
        assert (other_site["marketplace"], other_site["products"], other_site["new_entrants"]) == (site, 2, 1)
        assert other_site["previous_on"] == (date.today() - timedelta(days=7)).isoformat()
        s1, s2 = other_site["items"]
        assert (s1["asin"], s1["rank_change"], s1["mrp"], s2["new_on_chart"]) == ("S1", 4, 400.0, True)
        assert other_site["discounted_share"] == 0.5
        assert any("below Amazon" in f for f in response.json()["findings"])

        assert (await client.get("/market-discovery/charts/market", params={"category": "kitchen/1"}, headers=headers(token))).status_code == 404
        assert (await client.get("/market-discovery/charts/market", params={"category": "../x"}, headers=headers(token))).status_code == 422
        assert (await client.get("/market-discovery/charts/market", params={"category": department})).status_code in (401, 403)
