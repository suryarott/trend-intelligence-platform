"""Rank tracking for the client's own Amazon listings, read from the daily Amazon search snapshots: today's rank, the move against
about four weeks ago, "not in the top N" when absent (never rank 0), only products with an ASIN, and the weekly email's moves."""

import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from app import rank_tracking as rt
from app.tasks import reports

TODAY = date(2026, 10, 21)


def test_an_asin_is_read_from_the_external_id_or_the_sku_and_nothing_else_counts():
    assert rt.asin_of(SimpleNamespace(external_id="b0abc12345", sku=None)) == "B0ABC12345"
    assert rt.asin_of(SimpleNamespace(external_id=None, sku="0316769487")) == "0316769487"  # a book's ISBN-10
    assert rt.asin_of(SimpleNamespace(external_id="gid://shopify/1", sku="MAT-001")) is None
    assert rt.asin_of(SimpleNamespace(external_id=None, sku="ABCDEFGHIJ")) is None  # ten characters but not an Amazon id


def test_the_move_is_against_the_newest_capture_at_least_the_gap_older():
    old, mid, new = TODAY - timedelta(days=28), TODAY - timedelta(days=10), TODAY
    days = {old: {"B0AAAAAAAA": 30}, mid: {"B0AAAAAAAA": 12}, new: {"B0AAAAAAAA": 8, "B0BBBBBBBB": 3}}
    depths = {old: 50, mid: 52, new: 54}
    listings = [("p1", "Cork Mat", "B0AAAAAAAA"), ("p2", "Strap", "B0BBBBBBBB"), ("p3", "Block", "B0CCCCCCCC")]
    a, b, c = rt.ranks_from(days, depths, listings, gap_days=21)
    assert (a.rank, a.rank_before, a.change, a.before_on) == (8, 30, 22, old)  # 28 days ago, not the 10-day-old capture
    assert (b.rank, b.rank_before, b.change) == (3, None, None)  # new in the results: no move to report
    assert (c.rank, c.depth, c.change) == (None, 54, None)  # not in today's top 54
    assert rt.ranks_from({}, {}, listings, 21) == []  # no snapshot for the phrase: nothing to say


async def test_ranks_are_read_for_the_clients_own_phrases_from_the_snapshots(admin_conn):
    tag = uuid.uuid4().hex[:6]
    phrase = f"cork yoga mat {tag}"
    for day, rows in ((TODAY - timedelta(days=28), [("B0MINE0001", 40), ("B0OTHER001", 1)]), (TODAY, [("B0MINE0001", 9), ("B0OTHER001", 2), ("B0OTHER002", 50)])):
        for asin, rank in rows:
            await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank) VALUES ($1, $2, $3, $4)", day, phrase, asin, rank)
    try:
        from app.db import fresh_worker_session

        mine = SimpleNamespace(id=uuid.uuid4(), name="Cork Mat", external_id=None, sku="B0MINE0001")
        missing = SimpleNamespace(id=uuid.uuid4(), name="Cork Block", external_id="B0NOTTHERE", sku=None)
        no_asin = SimpleNamespace(id=uuid.uuid4(), name="Strap", external_id=None, sku="STRAP-1")
        async with fresh_worker_session() as db:
            found = await rt.listing_ranks(db, {phrase: [mine, missing, no_asin], f"no snapshot {tag}": [mine]}, today=TODAY)
        assert list(found) == [phrase]
        by = {r.product: r for r in found[phrase]}
        assert set(by) == {"Cork Mat", "Cork Block"}  # the product without an ASIN is not tracked
        assert (by["Cork Mat"].rank, by["Cork Mat"].change) == (9, 31)
        assert (by["Cork Block"].rank, by["Cork Block"].depth) == (None, 50)
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)


def _rank(product, rank, before, depth=54):
    return rt.ListingRank(product_id="p", product=product, asin="B0AAAAAAAA", captured_on=TODAY, rank=rank, depth=depth, before_on=TODAY - timedelta(days=7),
                          rank_before=before, change=None if rank is None or before is None else before - rank)


def test_the_email_names_each_move_and_a_listing_that_dropped_out():
    start = datetime(2026, 10, 14, tzinfo=timezone.utc)
    out = reports._render_html(start, start + timedelta(days=7), [], moves=[("yoga mat", _rank("Cork <Mat>", 4, 12)), ("yoga block", _rank("Block", None, 20))])
    assert "Your Amazon ranks moved" in out and "/keywords" in out
    assert "Cork &lt;Mat&gt;</strong> under “yoga mat”: up 8 places to #4 (was #12)" in out
    assert "dropped out of the top 54 (was #20)" in out
    assert "ranks moved" not in reports._render_html(start, start, [])
