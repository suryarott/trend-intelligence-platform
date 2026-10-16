"""Amazon Best Sellers charts (app/connectors/amazon_bestsellers.py and the daily task): parsing, the Actor runs (faked) and their cost, and the
task's stops. The chart list itself was checked against live data on 2026-10-11 (each code returned the products it names)."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from app import tasks
from app.config import settings
from app.connectors import amazon_bestsellers as ab
from app.connectors.apify_social import ApifyBudgetReached, RunOutcome

DAY = date(2026, 10, 11)
DOGS = ab.Chart("pet-supplies/2975312011", "Dog supplies", "Pet Supplies")

# The app's industries (apps/api app/market_ideas.py): a client sees the charts of the industries it chose, so each needs one.
INDUSTRIES = [
    "Fitness & Gym Equipment", "Health & Nutritional Supplements", "Outdoor & Sporting Equipment", "Apparel & Footwear", "Consumer Electronics",
    "Home Goods & Furniture", "Beauty & Personal Care", "Pet Supplies", "Food & Beverage", "Toys & Games", "Baby & Kids Products",
    "Jewelry & Accessories", "Automotive & Motorcycle", "Office & Business Supplies", "Travel & Luggage", "Tools & Home Improvement",
    "Arts, Crafts & Hobbies",
]


def item(asin="B000000001", rank=1, **over):
    base = {"asin": asin, "rank": rank, "title": f"Product {asin}", "price": 22.99, "rating": 4.4, "reviews_count": 5237, "category": "pet-supplies"}
    return {**base, **over}


# --- the chart list --------------------------------------------------------------------------------------------------------------


def test_every_industry_has_a_chart_and_no_chart_is_listed_twice():
    keys = [c.key for c in ab.CHARTS]
    assert len(keys) == len(set(keys))
    assert {c.industry for c in ab.CHARTS} == set(INDUSTRIES)
    assert all(c.key and not c.key.startswith("/") and " " not in c.key and c.label for c in ab.CHARTS)


def test_the_run_input_asks_for_the_us_best_sellers_list_with_the_limit():
    assert ab.chart_input(DOGS, 30) == {"category": "pet-supplies/2975312011", "marketplace": "com", "list_type": "bestsellers", "limit": 30}


# --- parsing ---------------------------------------------------------------------------------------------------------------------


def test_a_product_becomes_a_row_with_its_chart_and_clean_numbers():
    (row,) = ab.parse_chart([item(title="  Dr.   Elsey's\nCat Litter ", price="22.99", rating="4.4", reviews_count="5237")], DOGS, DAY)
    assert row == {
        "captured_on": DAY, "marketplace": "com", "list_key": "pet-supplies/2975312011", "list_label": "Dog supplies", "industry": "Pet Supplies",
        "rank": 1, "asin": "B000000001", "title": "Dr. Elsey's Cat Litter", "price": 22.99, "rating": 4.4, "reviews": 5237,
        "image_url": None,
    }


def test_missing_or_impossible_numbers_stay_empty_and_the_row_is_kept():
    (row,) = ab.parse_chart([item(price=None, rating=7.2, reviews_count="many")], DOGS, DAY)
    assert (row["price"], row["rating"], row["reviews"]) == (None, None, None)
    (row,) = ab.parse_chart([item(reviews_count=-5)], DOGS, DAY)
    assert row["reviews"] is None
    (row,) = ab.parse_chart([item(price=0, rating=0)], DOGS, DAY)
    assert (row["price"], row["rating"]) == (None, 0.0)  # a zero price is no price; a zero rating is a rating


def test_a_product_without_a_real_asin_rank_or_title_is_skipped_and_so_is_a_repeat():
    rows = ab.parse_chart([
        item("B000000001", 1), item("B000000001", 9),  # a repeat: the first (best) rank is kept
        item("../etc/passwd", 2),  # not an ASIN: it ends up in a link
        item("b000000002", 3, title="lower case asin"),  # accepted, upper-cased
        item("B000000003", None), item("B000000004", 0), item("B000000005", "x"), item("B000000007", -3),  # no usable rank
        item("B000000006", 4, title="   "), item(None, 5), "not a dict", None,
    ], DOGS, DAY)
    assert [(r["asin"], r["rank"]) for r in rows] == [("B000000001", 1), ("B000000002", 3)]


def test_rank_gaps_are_kept_as_amazon_shows_them():
    rows = ab.parse_chart([item("B000000001", 1), item("B000000002", 4)], DOGS, DAY)
    assert [r["rank"] for r in rows] == [1, 4]


# --- the Actor runs --------------------------------------------------------------------------------------------------------------


def _fake_runs(monkeypatch, per_chart, budget_error=None):
    asked = []

    async def run_actor(client, actor_id, run_input, max_items, timeout_seconds=0):
        asked.append((actor_id, run_input["category"], run_input["limit"], max_items, timeout_seconds))
        outcome = per_chart[run_input["category"]]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def budget(client):
        if budget_error:
            raise budget_error

    monkeypatch.setattr(settings, "apify_api_token", "token")
    monkeypatch.setattr(settings, "amazon_bestsellers_per_list", 30)
    monkeypatch.setattr(settings, "amazon_bestsellers_timeout_seconds", 120)
    monkeypatch.setattr(ab, "_run_actor", run_actor)
    monkeypatch.setattr(ab, "check_monthly_budget", budget)
    return asked


def test_each_chart_is_one_run_costed_by_the_products_returned_and_one_failure_does_not_stop_the_rest(monkeypatch):
    cats = ab.Chart("sporting-goods", "Sports & Outdoors", "Outdoor & Sporting Equipment")
    empty = ab.Chart("apparel", "Clothing", "Apparel & Footwear")
    broken = ab.Chart("beauty", "Beauty", "Beauty & Personal Care")
    asked = _fake_runs(monkeypatch, {
        DOGS.key: RunOutcome(run_id="r1", items=[item("B000000001", 1), item("B000000002", 2)], cost_usd=0.0, problem=None),  # the Actor reports 0 for pay per event
        cats.key: RunOutcome(run_id="r2", items=[item("B000000003", 1)], cost_usd=0.0, problem=None),
        empty.key: RunOutcome(run_id="r3", items=[], cost_usd=0.0, problem="run FAILED: blocked"),
        broken.key: RuntimeError("boom"),
    })
    archived = []

    async def keep(kind, source, data, **meta):
        archived.append((kind, source, len(data), meta))

    monkeypatch.setattr(ab, "archive", keep)
    result = asyncio.run(ab.fetch_bestsellers([DOGS, cats, empty, broken], DAY))
    assert sorted(r["asin"] for r in result.rows) == ["B000000001", "B000000002", "B000000003"]
    assert result.run_ids == ["r1", "r2", "r3"]
    assert [(a[0], a[1], a[2], a[3]["list_key"], a[3]["problem"]) for a in archived] == [
        ("api", "apify_amazon_bestsellers", 2, DOGS.key, None), ("api", "apify_amazon_bestsellers", 1, cats.key, None),
        ("api", "apify_amazon_bestsellers", 0, empty.key, "run FAILED: blocked"),
    ]  # the whole record is kept, an empty or failed run too; a run that raised has nothing to keep
    assert result.failed == ["apparel: no usable products (run FAILED: blocked)", "beauty: boom"]
    assert result.cost_usd == pytest.approx(3 * ab.PRICE_PER_RUN + 3 * ab.PRICE_PER_PRODUCT)  # three runs, three products
    assert sorted(asked) == sorted((ab.ACTOR, c.key, 30, 30, 120) for c in (DOGS, cats, empty, broken))  # the limit is also Apify's own item cap


def test_the_apify_monthly_budget_stops_the_whole_read_before_any_run(monkeypatch):
    asked = _fake_runs(monkeypatch, {}, budget_error=ApifyBudgetReached("Apify budget reached"))
    with pytest.raises(ApifyBudgetReached):
        asyncio.run(ab.fetch_bestsellers([DOGS], DAY))
    assert asked == []


# --- the daily task --------------------------------------------------------------------------------------------------------------


class Stub:
    def __init__(self, monkeypatch, last=None, switch=True, budget=True, fetch_error=None, industries=None):
        self.asked, self.reserved, self.inserted = [], [], []
        monkeypatch.setattr(settings, "amazon_bestsellers_enabled", True)
        monkeypatch.setattr(settings, "apify_api_token", "token")
        monkeypatch.setattr(settings, "amazon_bestsellers_refresh_days", 6)
        monkeypatch.setattr(settings, "amazon_bestsellers_per_list", 30)
        monkeypatch.setattr(settings, "amazon_bestsellers_max_lists_per_run", 30)
        outer = self

        async def dates(keys):
            return {k: d for k, d in (last or {}).items() if k in keys}

        async def on(name):
            assert name == "amazon_bestsellers"
            return switch

        async def reserve(source, limit, period="month", cost=1):
            outer.reserved.append((source, limit, period, cost))
            return budget

        async def insert(rows):
            outer.inserted.extend(rows)
            return len(rows)

        async def fetch(due, today):
            outer.asked.append([c.key for c in due])
            if fetch_error:
                raise fetch_error
            return ab.ChartResult(rows=[{"list_key": c.key} for c in due], failed=["x: nothing"], cost_usd=0.5)

        async def chosen():
            return {c.industry for c in ab.CHARTS} if industries is None else industries

        monkeypatch.setattr(tasks, "chosen_industries", chosen)
        monkeypatch.setattr(tasks, "bestseller_snapshot_dates", dates)
        monkeypatch.setattr(tasks, "switch_is_on", on)
        monkeypatch.setattr(tasks, "try_reserve", reserve)
        monkeypatch.setattr(tasks, "insert_bestseller_snapshots", insert)
        monkeypatch.setattr(ab, "fetch_bestsellers", fetch)


def test_the_task_reads_every_chart_that_has_no_snapshot_and_claims_the_daily_budget_for_them(monkeypatch):
    stub = Stub(monkeypatch)
    out = asyncio.run(tasks._run_amazon_bestsellers())
    assert stub.asked == [[c.key for c in ab.CHARTS]]
    assert stub.reserved == [("apify_amazon_bestsellers", settings.amazon_bestsellers_daily_budget, "day", len(ab.CHARTS) * 30)]
    assert out == {"charts": len(ab.CHARTS), "due": len(ab.CHARTS), "inserted": len(ab.CHARTS), "failed": ["x: nothing"], "cost_usd": 0.5}


def test_only_the_charts_of_industries_a_client_chose_are_read(monkeypatch):
    stub = Stub(monkeypatch, industries={"Pet Supplies", "Musical instruments"})  # a custom industry has no chart
    out = asyncio.run(tasks._run_amazon_bestsellers())
    assert stub.asked == [["pet-supplies", "pet-supplies/2975312011"]] and out["charts"] == 2
    assert stub.reserved[0][3] == 2 * 30
    stub = Stub(monkeypatch, industries=set())  # no client yet: nothing bought
    assert asyncio.run(tasks._run_amazon_bestsellers()) == {"charts": 0, "due": 0} and stub.asked == [] and stub.reserved == []


def test_only_charts_whose_last_snapshot_is_old_enough_are_read(monkeypatch):
    today = datetime.now(timezone.utc).date()  # the task's own clock
    last = {c.key: today - timedelta(days=2) for c in ab.CHARTS}  # all fresh
    last[ab.CHARTS[0].key] = today - timedelta(days=6)  # exactly due
    last[ab.CHARTS[1].key] = today - timedelta(days=5)  # one day early
    del last[ab.CHARTS[2].key]  # never read
    stub = Stub(monkeypatch, last=last)
    asyncio.run(tasks._run_amazon_bestsellers())
    assert stub.asked == [[ab.CHARTS[0].key, ab.CHARTS[2].key]]


def test_nothing_due_means_no_paid_call_and_a_run_is_capped(monkeypatch):
    today = datetime.now(timezone.utc).date()  # the task's own clock
    stub = Stub(monkeypatch, last={c.key: today for c in ab.CHARTS})
    assert asyncio.run(tasks._run_amazon_bestsellers()) == {"charts": len(ab.CHARTS), "due": 0} and stub.asked == [] and stub.reserved == []
    stub = Stub(monkeypatch)
    monkeypatch.setattr(settings, "amazon_bestsellers_max_lists_per_run", 5)
    asyncio.run(tasks._run_amazon_bestsellers())
    assert stub.asked == [[c.key for c in ab.CHARTS[:5]]] and stub.reserved[0][3] == 150


@pytest.mark.parametrize("what", ["env off", "no token", "admin switch off", "budget used up", "apify monthly budget"])
def test_the_task_buys_nothing_when_it_is_off_or_out_of_budget_and_only_says_why_when_that_is_a_problem(monkeypatch, what):
    stub = Stub(
        monkeypatch, switch=what != "admin switch off", budget=what != "budget used up",
        fetch_error=ApifyBudgetReached("Apify budget reached: $18.10 used this month of $18.00") if what == "apify monthly budget" else None,
    )
    if what == "env off":
        monkeypatch.setattr(settings, "amazon_bestsellers_enabled", False)
    if what == "no token":
        monkeypatch.setattr(settings, "apify_api_token", "")
    out = asyncio.run(tasks._run_amazon_bestsellers())
    assert out["skipped_disabled"] is True and stub.inserted == []
    if what in ("env off", "admin switch off"):
        assert "reason" not in out  # a feature nobody turned on is not a problem to alert about
        assert stub.asked == []
    else:
        assert out["reason"]
        if what == "no token":
            assert "apify_api_token" in out["reason"]  # the admin is told what is missing


def test_a_chart_product_keeps_its_https_image_from_either_field():
    rows = ab.parse_chart([item(asin="B000000001", rank=1, image_url="https://images-na.ssl-images-amazon.com/images/I/41Z.jpg"),
                           item(asin="B000000002", rank=2, image="https://images-na.ssl-images-amazon.com/images/I/42Z.jpg"),
                           item(asin="B000000003", rank=3, image_url="data:image/png;base64,xx")], DOGS, DAY)
    assert [r["image_url"] for r in rows] == ["https://images-na.ssl-images-amazon.com/images/I/41Z.jpg",
                                              "https://images-na.ssl-images-amazon.com/images/I/42Z.jpg", None]
