"""A search phrase's daily market reading (app/market_readings.py, app/tasks/market_readings.py): page-1 demand, price and discount
from that day's results, and churn, same-product price change and review gain against page 1 seven days before."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.config import settings
from app.db import fresh_worker_session
from app.market_readings import upsert_readings
from app.tasks.market_readings import compute_market_readings


async def _amazon(conn, day, phrase, asin, rank, price, bought, reviews, offers=()):
    await conn.execute(
        "INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank, price, reviews, bought_past_month, special_offers) "
        "VALUES ($1, $2, $3, $4, $4, $5, $6, $7, $8)", day, phrase, asin, rank, price, reviews, bought, list(offers))


async def _flipkart(conn, day, query, pid, rank, price, mrp, ratings, country="IN"):
    await conn.execute(
        "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, mrp, "
        "currency, rating_count, url, source) VALUES ('flipkart', $1, $2, 'search', $3, $4, $5, 't', $6, $7, 'INR', $8, 'u', 'collector')",
        country, day, query, rank, pid, price, mrp, ratings)


async def _readings(conn, phrase):
    rows = await conn.fetch("SELECT * FROM phrase_market_readings WHERE phrase = $1 ORDER BY marketplace, captured_on", phrase)
    return {(r["marketplace"], r["captured_on"]): dict(r) for r in rows}


@pytest.fixture
async def phrase(admin_conn):
    name = f"yoga mat {uuid.uuid4().hex[:6]}"
    yield name
    for table, column in (("amazon_listing_snapshots", "phrase"), ("marketplace_listing_snapshots", "query"), ("phrase_market_readings", "phrase")):
        await admin_conn.execute(f"DELETE FROM {table} WHERE {column} = $1", name)


async def test_a_day_reads_demand_price_and_discount_and_a_week_reads_churn_price_change_and_reviews(admin_conn, phrase):
    today = date(2026, 11, 20)
    week_ago = today - timedelta(days=7)
    # a week ago: A, B, C on page 1; today B and C stay (B 10% dearer, C unchanged), D is new, A dropped out
    for asin, rank, price, reviews in (("A", 1, 10, 100), ("B", 2, 20, 200), ("C", 3, 30, 300)):
        await _amazon(admin_conn, week_ago, phrase, asin, rank, price, 100, reviews)
    await _amazon(admin_conn, today, phrase, "B", 1, 22, 300, 270, ["Limited time deal"])
    await _amazon(admin_conn, today, phrase, "C", 2, 30, 200, 307)
    await _amazon(admin_conn, today, phrase, "D", 3, 40, None, 5)
    await _amazon(admin_conn, today, phrase, "E", 21, 1, 9999, 9)  # below page 1: not read

    async with fresh_worker_session() as db:  # the worker's role: proves its grants too
        assert await upsert_readings(db, week_ago, "US") >= 2
        await db.commit()
    readings = await _readings(admin_conn, phrase)
    now = readings[("amazon", today)]
    assert now["listings"] == 3 and now["demand"] == 500  # 2 of 3 show "bought past month": most do, so it's summed
    assert float(now["median_price"]) == 30.0 and now["discount_share"] == pytest.approx(1 / 3)
    assert now["churn_7d"] == pytest.approx(1 / 3)  # D is new
    assert now["price_change_7d"] == pytest.approx(0.05)  # median of B +10% and C 0%
    assert now["review_gain_per_day"] == pytest.approx(5.5)  # median of B 70/7 and C 7/7
    before = readings[("amazon", week_ago)]
    assert before["demand"] == 300 and before["churn_7d"] is None and before["price_change_7d"] is None  # no page 1 two weeks ago


async def test_marketplaces_read_discount_from_the_list_price_and_only_their_own_market(admin_conn, phrase):
    today = date(2026, 11, 20)
    await _flipkart(admin_conn, today - timedelta(days=7), phrase, "F1", 1, 500, None, 10)
    await _flipkart(admin_conn, today, phrase, "F1", 1, 450, 900, 80)
    await _flipkart(admin_conn, today, phrase, "F2", 2, 600, None, 3)  # no list price: left out of the discount share
    await _flipkart(admin_conn, today, phrase, "F9", 1, 1, 2, 1, country="US")  # the other market's row
    async with fresh_worker_session() as db:
        await upsert_readings(db, today, "IN")
        await db.commit()
    now = (await _readings(admin_conn, phrase))[("flipkart", today)]
    assert now["listings"] == 2 and now["demand"] is None
    assert now["discount_share"] == 1.0  # the one result showing a list price is below it
    assert now["churn_7d"] == pytest.approx(0.5) and now["price_change_7d"] == pytest.approx(-0.1)
    assert now["review_gain_per_day"] == pytest.approx(10.0)


async def test_an_unknown_market_fails():
    async with fresh_worker_session() as db:
        with pytest.raises(ValueError, match="unknown market"):
            await upsert_readings(db, date(2026, 11, 20), "UK")


async def test_the_task_reads_the_last_three_days_of_its_own_market(admin_conn, phrase, monkeypatch):
    monkeypatch.setattr(settings, "market", "US")
    today = datetime.now(timezone.utc).date()
    await _amazon(admin_conn, today - timedelta(days=3), phrase, "OLD", 1, 10, 100, 1)  # outside the window
    await _amazon(admin_conn, today, phrase, "NEW", 1, 10, 100, 1)
    result = await compute_market_readings()
    assert result["market"] == "US" and result["since"] == (today - timedelta(days=2)).isoformat()
    readings = await _readings(admin_conn, phrase)
    assert set(readings) == {("amazon", today)}
    await _amazon(admin_conn, today, phrase, "NEW2", 2, 30, 100, 1)  # a late result for the day: the re-run replaces the reading
    await compute_market_readings()
    assert (await _readings(admin_conn, phrase))[("amazon", today)]["listings"] == 2
