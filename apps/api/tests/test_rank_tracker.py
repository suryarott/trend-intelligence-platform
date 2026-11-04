"""Rank tracker, phase 1 (app/rank_tracking.py, app/routers/rank_tracker.py): the organic place is shown (sponsored slots not counted), a
change is only worked out between readings of the same kind, each product's own phrase plus the phrases it tracks are ranked with the
week's change, the overview counts, monthly searches and history, and nothing of another client leaks: not its products, not its tracked
phrases, and not even whether one of its phrases is read."""

import json
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app import rank_tracking as rt
from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import rank_tracker as rk

TODAY = date.today()


def test_a_change_is_only_worked_out_between_two_readings_of_the_same_kind():
    old, new = TODAY - timedelta(days=7), TODAY
    listing = [("p", "Mat", "B0AAAAAAAA")]
    (mixed,) = rt.ranks_from({old: {"B0AAAAAAAA": 12}, new: {"B0AAAAAAAA": 4}}, {old: 54, new: 50}, listing, 6, organic_days={new})
    assert (mixed.rank, mixed.rank_before, mixed.change, mixed.organic) == (4, 12, None, True)  # old page place vs new organic place: no move
    (same,) = rt.ranks_from({old: {"B0AAAAAAAA": 12}, new: {"B0AAAAAAAA": 4}}, {old: 50, new: 50}, listing, 6, organic_days={old, new})
    assert same.change == 8


@pytest.fixture
async def shop(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    mat, strap, block, secret = f"cork yoga mat {tag}", f"yoga strap {tag}", f"yoga block {tag}", f"secret mat {tag}"
    org, other = await make_org(), await make_org()

    async def product(o, name, phrase, status="active", sku=None):
        return await admin_conn.fetchval("INSERT INTO products (organization_id, name, sku, source, status, attributes) VALUES ($1, $2, $3, 'manual', $4, $5::jsonb) RETURNING id",
                                         o, name, sku, status, json.dumps({"search_query": [phrase]}))

    pid = await product(org, "Cork Mat", mat, sku="B0MINE0001")
    strap_pid = await product(org, "Strap", strap, sku="STRAP-1")  # no ASIN
    await product(org, "Block idea", block, status="watchlist")  # a market idea: its phrase is read too
    other_pid = await product(other, "Their Mat", secret, sku="B0THEIRS01")
    for day, phrase, asin, page, organic in [
        (TODAY - timedelta(days=14), mat, "B0MINE0001", 30, None),  # written before migration 0097: page place only
        (TODAY - timedelta(days=7), mat, "B0MINE0001", 11, 10),
        (TODAY, mat, "B0MINE0001", 6, 4),  # two ads above it: the page says 6, the organic place is 4
        (TODAY, mat, "B0OTHER001", 52, 50),
        (TODAY, block, "B0OTHER002", 51, 50),  # my listing is not in this read
        (TODAY, secret, "B0MINE0001", 3, 3),  # another client's phrase: must never show for this client
    ]:
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank) VALUES ($1, $2, $3, $4, $5)",
                                 day, phrase, asin, page, organic)
    await admin_conn.execute("INSERT INTO keyword_search_volume (keyword, search_volume) VALUES ($1, 9000)", mat)
    yield type("Shop", (), dict(org=org, other=other, pid=pid, strap_pid=strap_pid, other_pid=other_pid, mat=mat, strap=strap, block=block, secret=secret, tag=tag))
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", [mat, block, secret])
    await admin_conn.execute("DELETE FROM keyword_search_volume WHERE keyword = $1", mat)


async def call(org, fn, *args, role="client_admin"):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, CurrentUser(user_id=uuid.uuid4(), organization_id=org, role=role), db)


async def test_own_phrase_and_tracked_phrases_are_ranked_with_the_weeks_change_and_another_clients_phrase_is_never_read(shop):
    for phrase in (shop.block, shop.secret, f"brand new {shop.tag}"):
        await call(shop.org, rk.track, rk.TrackIn(product_id=shop.pid, phrase=phrase.upper() + "  "))  # cleaned: lower case, trimmed
    out = await call(shop.org, rk.get_tracker)
    mat, strap = out.products
    assert (mat.product, mat.asin, strap.product, strap.asin) == ("Cork Mat", "B0MINE0001", "Strap", None)
    by = {r.phrase: r for r in mat.phrases}
    own = by[shop.mat]
    assert (own.tracked_id, own.status, own.rank, own.organic, own.rank_before, own.change, own.monthly_searches) == (None, "ranked", 4, True, 10, 6, 9000)
    assert (by[shop.block].status, by[shop.block].depth) == ("not_found", 50)  # read, my listing is not in the top 50
    assert by[shop.secret].status == "not_read"  # another client's phrase: the capture exists but is not this client's to see
    assert by[f"brand new {shop.tag}"].status == "not_read"
    assert (mat.top10, mat.top50, mat.not_found, mat.not_read, mat.top10_before) == (1, 1, 1, 2, 1)
    assert [r.status for r in strap.phrases] == ["no_asin"]
    assert shop.secret not in out.available_phrases and {shop.mat, shop.strap, shop.block} <= set(out.available_phrases)
    assert (out.tracked, out.cap, out.as_of) == (3, 50, TODAY)


async def test_history_is_every_capture_with_its_kind_and_nothing_for_a_phrase_the_client_does_not_own(shop):
    points = await call(shop.org, rk.get_history, shop.pid, shop.mat.upper())
    assert [(p.captured_on, p.rank, p.organic) for p in points] == [
        (TODAY - timedelta(days=14), 30, False), (TODAY - timedelta(days=7), 10, True), (TODAY, 4, True)]
    assert await call(shop.org, rk.get_history, shop.pid, shop.secret) == []
    with pytest.raises(HTTPException) as e:
        await call(shop.org, rk.get_history, shop.other_pid, shop.secret)  # another client's product
    assert e.value.status_code == 404


async def test_tracking_is_capped_idempotent_and_private_to_the_client(shop, monkeypatch):
    first = await call(shop.org, rk.track, rk.TrackIn(product_id=shop.pid, phrase=shop.block, tag="core"))
    again = await call(shop.org, rk.track, rk.TrackIn(product_id=shop.pid, phrase=shop.block))
    assert (again.id, again.tag) == (first.id, "core")  # the same phrase twice is one row
    monkeypatch.setattr(rk.settings, "tracked_keywords_per_org", 1)
    with pytest.raises(HTTPException) as e:
        await call(shop.org, rk.track, rk.TrackIn(product_id=shop.strap_pid, phrase=shop.mat))
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        await call(shop.org, rk.track, rk.TrackIn(product_id=shop.other_pid, phrase=shop.block))  # another client's product
    assert e.value.status_code == 404

    theirs = await call(shop.other, rk.get_tracker)
    assert [p.product for p in theirs.products] == ["Their Mat"] and theirs.tracked == 0  # nothing of the first client
    with pytest.raises(HTTPException) as e:
        await call(shop.other, rk.untrack, uuid.UUID(first.id))  # cannot remove another client's row
    assert e.value.status_code == 404
    await call(shop.org, rk.untrack, uuid.UUID(first.id))
    assert (await call(shop.org, rk.get_tracker)).tracked == 0


async def test_the_keywords_page_and_email_now_use_the_organic_place(shop):
    async with fresh_worker_session() as db:
        await set_tenant(db, shop.org)
        mine = type("P", (), dict(id=shop.pid, name="Cork Mat", external_id=None, sku="B0MINE0001"))
        (r,) = (await rt.listing_ranks(db, {shop.mat: [mine]}, gap_days=6))[shop.mat]
    assert (r.rank, r.organic, r.change) == (4, True, 6)
