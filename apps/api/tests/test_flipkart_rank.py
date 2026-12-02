"""Flipkart rank tracking (app/flipkart.py, India): the client's own Flipkart listing is found by its FSN in the Flipkart searches the
scraper saves (an FSN product_id, or an older row's pid= link), a place counts as held only when the reading before had it too, a change is
worked out only for a held place, and only on the India server."""

import json
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app import flipkart as fk
from app.config import settings
from app.routers import rank_tracker as rk
from tests.test_rank_tracker import call

TODAY = date.today()
FSN = "KTAGZ7YQH8XJ2MPA"
D7, D1 = TODAY - timedelta(days=7), TODAY - timedelta(days=1)


def readings(rows):
    out: dict[str, fk.Readings] = {}
    for day, place, product_id, url in rows:
        fk.add_row(out, "kurta", day, place, product_id, url)
    return out["kurta"]


def test_an_fsn_comes_from_the_product_id_or_an_older_rows_link():
    assert fk.row_fsn(FSN, None) == FSN
    assert fk.row_fsn("/cotton-kurta/p/itm0a1b2c3d4e5f6", f"https://www.flipkart.com/cotton-kurta/p/itm0a1?pid={FSN}&lid=LST1") == FSN
    assert fk.row_fsn("/x/p/itm1", "https://www.flipkart.com/x/p/itm1?lid=LST1") is None


def test_a_held_place_moves_a_reshuffled_one_does_not():
    held = readings([(D7, 20, FSN, None), (D1, 9, FSN, None), (TODAY, 5, FSN, None), (TODAY, 40, "OTHERAAAABBBBCCC", None)])
    r = fk.rank_of(held, FSN, 6)
    assert (r.captured_on, r.rank, r.depth, r.held, r.before_on, r.rank_before, r.change) == (TODAY, 5, 40, True, D7, 20, 15)
    once = fk.rank_of(readings([(D7, 20, FSN, None), (D1, 30, "OTHERAAAABBBBCCC", None), (TODAY, 5, FSN, None)]), FSN, 6)
    assert (once.rank, once.held, once.rank_before, once.change) == (5, False, 20, None)  # in today's shuffle only: no move claimed
    gone = fk.rank_of(readings([(D7, 20, FSN, None), (TODAY, 30, "OTHERAAAABBBBCCC", None)]), FSN, 6)
    assert (gone.rank, gone.depth, gone.change) == (None, 30, None)
    assert fk.rank_of(None, FSN, 6) is None
    best = readings([(TODAY, 12, FSN, None), (TODAY, 3, "/old/p/itm9", f"https://www.flipkart.com/old/p/itm9?pid={FSN}")])
    assert fk.rank_of(best, FSN, 6).rank == 3  # the same listing twice on a page: its best place


@pytest.fixture
async def kurta_shop(admin_conn, make_org, monkeypatch):
    monkeypatch.setattr(settings, "market", "IN")
    tag = uuid.uuid4().hex[:6]
    phrase, secret = f"cotton kurta {tag}", f"silk saree {tag}"
    org, other = await make_org(), await make_org()
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes, flipkart_fsn) VALUES ($1, 'Kurta', 'manual', 'active', $2::jsonb, $3) RETURNING id",
        org, json.dumps({"search_query": [phrase]}), FSN)
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status, attributes, flipkart_fsn) VALUES ($1, 'Saree', 'manual', 'active', $2::jsonb, $3)",
        other, json.dumps({"search_query": [secret]}), FSN)
    for day, query, place, product_id, url in [
        (D7, phrase, 18, "/cotton-kurta/p/itm0a1", f"https://www.flipkart.com/cotton-kurta/p/itm0a1?pid={FSN}&lid=LST1"),  # an older row
        (D1, phrase, 9, FSN, "https://www.flipkart.com/cotton-kurta/p/itm0a1?pid=" + FSN),
        (TODAY, phrase, 4, FSN, "https://www.flipkart.com/cotton-kurta/p/itm0a1?pid=" + FSN),
        (TODAY, phrase, 40, "OTHERAAAABBBBCCC", "https://www.flipkart.com/x/p/itm2?pid=OTHERAAAABBBBCCC"),
        (TODAY, secret, 1, FSN, "https://www.flipkart.com/x/p/itm3?pid=" + FSN),  # another client's phrase: never read for this client
    ]:
        await admin_conn.execute(
            "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency, url, source)"
            " VALUES ('flipkart', 'IN', $1, 'search', $2, $3, $4, 'Cotton kurta', 499, 'INR', $5, 'scraper')", day, query, place, product_id, url)
    yield type("Shop", (), dict(org=org, pid=pid, phrase=phrase, secret=secret))
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = ANY($1)", [phrase, secret])


async def test_the_india_tracker_shows_the_flipkart_place_next_to_amazons(kurta_shop):
    await call(kurta_shop.org, rk.track, rk.TrackIn(product_id=kurta_shop.pid, phrase=kurta_shop.secret))
    out = await call(kurta_shop.org, rk.get_tracker)
    (kurta,) = out.products
    assert kurta.flipkart_fsn == FSN and kurta.asin is None
    by = {r.phrase: r for r in kurta.phrases}
    own = by[kurta_shop.phrase]
    assert own.status == "no_asin"  # no Amazon listing: the Flipkart one still ranks
    assert (own.flipkart.rank, own.flipkart.depth, own.flipkart.held, own.flipkart.rank_before, own.flipkart.change) == (4, 40, True, 18, 14)
    assert by[kurta_shop.secret].flipkart is None  # tracked today, read before: nothing of the other client's read shows
    body = (await call(kurta_shop.org, rk.export_csv)).body.decode()
    assert f"Kurta,yours on Flipkart,{FSN},{kurta_shop.phrase},,{TODAY},4,,,14," in body


async def test_the_us_tracker_reads_no_flipkart(kurta_shop, monkeypatch):
    monkeypatch.setattr(settings, "market", "US")
    out = await call(kurta_shop.org, rk.get_tracker)
    assert all(r.flipkart is None for p in out.products for r in p.phrases)


# --- velocity -----------------------------------------------------------------------------------------------------------------------


def test_velocity_is_ratings_a_day_and_places_a_week_never_a_sales_figure():
    newest = [(2, FSN, "https://www.flipkart.com/x", "Mine", 499, 999, 1300), (1, "RIVALAAAABBBBCCC", "https://www.flipkart.com/x", "Rival", 450, None, 500),
              (3, "/x/p/itm9", "https://www.flipkart.com/x/p/itm9?pid=NEWBAAAABBBBCCCC", "New", 300, 300, 10)]
    older = [(9, "/m/p/itm1", f"https://www.flipkart.com/m/p/itm1?pid={FSN}", "Mine", 499, 999, 600),  # an older row: matched by pid=
             (1, "RIVALAAAABBBBCCC", "https://www.flipkart.com/x", "Rival", 450, None, 520)]
    rival, mine, new = fk.velocity_rows(newest, older, 7, FSN)
    assert (rival.fsn, rival.rank) == ("RIVALAAAABBBBCCC", 1)
    assert (mine.yours, mine.rank_before, mine.places_per_week, mine.ratings_per_day, mine.discount_pct) == (True, 9, 7.0, 100.0, 50)
    assert (rival.places_per_week, rival.ratings_per_day, rival.discount_pct) == (0.0, None, None)  # the count went down: no pace
    assert (new.rank_before, new.places_per_week, new.ratings_per_day, new.discount_pct) == (None, None, None, None)
    alone = fk.velocity_rows(newest, [], None, FSN)
    assert all(v.ratings_per_day is None and v.places_per_week is None for v in alone)
    deep = [(i, f"P{i:015d}", "https://www.flipkart.com/x", "x", 1, None, 1) for i in range(1, 30)] + [(40, FSN, "https://www.flipkart.com/x", "Mine", 1, None, 1)]
    out = fk.velocity_rows(deep, [], None, FSN)
    assert len(out) == fk.VELOCITY_TOP + 1 and out[-1].yours  # my listing stays even below the top 20


async def test_the_velocity_route_compares_with_a_read_a_week_older_on_india_only(kurta_shop, admin_conn, monkeypatch):
    await admin_conn.execute("UPDATE marketplace_listing_snapshots SET rating_count = CASE WHEN captured_on = $2 THEN 140 ELSE 70 END"
                             " WHERE query = $1 AND url LIKE $3", kurta_shop.phrase, TODAY, f"%pid={FSN}%")
    (v,) = await call(kurta_shop.org, rk.flipkart_velocity, kurta_shop.pid)
    assert (v.phrase, v.captured_on, v.compared_on) == (kurta_shop.phrase, TODAY, D7)
    mine = next(x for x in v.listings if x.yours)
    assert (mine.rank, mine.rank_before, mine.places_per_week, mine.ratings_per_day) == (4, 18, 14.0, 10.0)
    monkeypatch.setattr(settings, "market", "US")
    with pytest.raises(HTTPException) as e:
        await call(kurta_shop.org, rk.flipkart_velocity, kurta_shop.pid)
    assert e.value.status_code == 409
