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
        (TODAY - timedelta(days=7), mat, "B0RIVAL001", 3, 2), (TODAY, mat, "B0RIVAL001", 3, 1),  # a listing above mine
    ]:
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank) VALUES ($1, $2, $3, $4, $5)",
                                 day, phrase, asin, page, organic)
    await admin_conn.execute("INSERT INTO keyword_search_volume (keyword, search_volume) VALUES ($1, 9000)", mat)
    for asin, page in (("B0RIVAL001", 1), ("B0MINE0001", 2)):  # both also bought an ad on the newest read
        await admin_conn.execute("INSERT INTO amazon_sponsored_snapshots (captured_on, phrase, asin, page_rank) VALUES ($1, $2, $3, $4)", TODAY, mat, asin, page)
    yield type("Shop", (), dict(org=org, other=other, pid=pid, strap_pid=strap_pid, other_pid=other_pid, mat=mat, strap=strap, block=block, secret=secret, tag=tag))
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", [mat, block, secret])
    await admin_conn.execute("DELETE FROM keyword_search_volume WHERE keyword = $1", mat)
    await admin_conn.execute("DELETE FROM amazon_sponsored_snapshots WHERE phrase = $1", mat)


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


# --- phase 2: competitors, sponsored places, rank events and alerts, export -----------------------------------------------------------


def _r(**over):
    base = dict(tracked_id=None, phrase="p", tag=None, status="ranked", rank=4, depth=50, organic=True, captured_on=TODAY, rank_before=10,
                before_on=TODAY - timedelta(days=7), change=6)
    return rt.TrackedRank(**{**base, **over})


@pytest.mark.parametrize("over,kinds", [
    ({}, ["moved_up"]),  # 10 -> 4: already in the top 10 a week before
    ({"rank_before": 12, "change": 8}, ["moved_up", "entered_top10"]),
    ({"rank": 9, "rank_before": 10, "change": 1}, []),  # a small move is not an event
    ({"rank": 14, "rank_before": 8, "change": -6}, ["moved_down", "left_top10"]),
    ({"rank": 14, "rank_before": 30, "change": 16}, ["moved_up", "entered_page1"]),  # onto page 1, not the top 10
    ({"rank": 5, "rank_before": 30, "change": 25}, ["moved_up", "entered_top10"]),  # straight into the top 10: one crossing, not two
    ({"rank": 15, "rank_before": 16, "change": 1}, []),  # already on page 1
    ({"rank": None, "status": "not_found", "change": None}, ["dropped_out"]),
    ({"rank_before": None, "change": None}, ["found"]),
    ({"rank_before": 30, "change": None}, []),  # readings of different kinds (old page place): no move, no top-10 crossing
    ({"before_on": None, "rank_before": None, "change": None}, []),  # nothing a week before to compare with
    ({"status": "not_read"}, []),
])
def test_rank_events_are_raised_only_for_real_changes(over, kinds):
    assert rt.event_kinds(_r(**over)) == kinds


async def test_competitors_and_sponsored_places_sit_next_to_my_rank_and_listings_above_me_are_offered(shop):
    added = await call(shop.org, rk.add_competitor, rk.CompetitorIn(product_id=shop.pid, asin="b0rival001", label="Rival"))
    out = await call(shop.org, rk.get_tracker)
    mat = out.products[0]
    own = next(r for r in mat.phrases if r.phrase == shop.mat)
    assert own.sponsored_rank == 2
    assert [(c.asin, c.label, c.rank, c.change, c.sponsored_rank) for c in own.competitors] == [("B0RIVAL001", "Rival", 1, 1, 1)]
    assert own.above == []  # the only listing above me is already followed
    assert [c.asin for c in mat.competitors] == ["B0RIVAL001"]
    await call(shop.org, rk.remove_competitor, uuid.UUID(added.id))
    own = next(r for r in (await call(shop.org, rk.get_tracker)).products[0].phrases if r.phrase == shop.mat)
    assert [(x.asin, x.rank) for x in own.above] == [("B0RIVAL001", 1)]  # offered again to pick from


async def test_a_competitor_must_be_a_real_asin_not_my_own_and_stays_private(shop):
    for asin in ("NOTANASIN1", "B0MINE0001"):
        with pytest.raises(HTTPException) as e:
            await call(shop.org, rk.add_competitor, rk.CompetitorIn(product_id=shop.pid, asin=asin))
        assert e.value.status_code == 422
    added = await call(shop.org, rk.add_competitor, rk.CompetitorIn(product_id=shop.pid, asin="B0RIVAL001"))
    with pytest.raises(HTTPException) as e:
        await call(shop.other, rk.remove_competitor, uuid.UUID(added.id))  # another client cannot remove it
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        await call(shop.org, rk.add_competitor, rk.CompetitorIn(product_id=shop.other_pid, asin="B0RIVAL001"))  # nor I follow on theirs
    assert e.value.status_code == 404


async def test_rank_events_are_kept_once_and_sent_only_through_a_rule_that_wants_them(shop, admin_conn, monkeypatch):
    from app.tasks import rank_events as re_task

    sent = []

    async def fake_deliver(db, rule, message):
        sent.append((rule.name, message))
        return "sent", ""

    monkeypatch.setattr(re_task, "_attempt_channel_delivery", fake_deliver)
    for name, rule in (("big moves", {"metric": "rank_event", "move": 10}), ("small moves", {"metric": "rank_event", "move": 5}),
                       ("top 10 only", {"metric": "rank_event", "kinds": ["entered_top10"]}), ("other", {"metric": "demand_event"})):
        await admin_conn.execute("INSERT INTO alert_rules (organization_id, name, rule_json, channel, active) VALUES ($1, $2, $3::jsonb, 'email', true)",
                                 shop.org, name, json.dumps(rule))
    try:
        async def run():
            async with fresh_worker_session() as db:
                await set_tenant(db, shop.org)
                created = await re_task.record_events(db, shop.org)
                delivered = await re_task.deliver(db, shop.org, created) if created else 0
                await db.commit()
            return [e.kind for _, e in created], delivered

        kinds, delivered = await run()
        assert kinds == ["moved_up"]  # 10 -> 4, organic both weeks; #10 was already in the top 10
        assert delivered == 1
        assert sent == [("small moves", f"Cork Mat moved up 6 places under “{shop.mat}” on Amazon: #4 (was #10)")]  # not "big moves" (10+), not "top 10 only"
        sent.clear()
        assert await run() == ([], 0) and sent == []  # the next day's run sends nothing again
        listed = await call(shop.org, rk.events)
        assert [(e.kind, e.notify_status) for e in listed] == [("moved_up", "sent")]
        assert await call(shop.other, rk.events) == []  # nothing of another client
    finally:
        await admin_conn.execute("DELETE FROM alert_rules WHERE organization_id = $1", shop.org)


async def test_the_export_has_my_rows_my_competitors_and_the_history(shop):
    await call(shop.org, rk.add_competitor, rk.CompetitorIn(product_id=shop.pid, asin="B0RIVAL001", label="Rival"))
    body = (await call(shop.org, rk.export_csv)).body.decode()
    lines = body.splitlines()
    assert lines[0].startswith("product,listing,asin,phrase")
    assert f"Cork Mat,yours,B0MINE0001,{shop.mat},,{TODAY},4,,2,6,9000,ranked" in lines
    assert f"Cork Mat,Rival,B0RIVAL001,{shop.mat},,{TODAY},1,,1,1,9000,competitor" in lines
    assert any(line.startswith(f"Cork Mat,yours (history),B0MINE0001,{shop.mat},,{TODAY - timedelta(days=14)},30") and line.endswith("page place (ads counted)")
               for line in lines)
    assert shop.secret not in body


# --- phase 3: new phrases read for the client, rising phrases, the publish list ---------------------------------------------------


async def test_a_new_tracked_phrase_shows_only_reads_made_after_the_client_started_tracking_it(shop, admin_conn):
    new = f"cork mat thick {shop.tag}"
    await admin_conn.execute("INSERT INTO tracked_keywords (organization_id, product_id, phrase, created_at) VALUES ($1, $2, $3, now() - interval '3 days')",
                             shop.org, shop.pid, new)
    for day, place in ((TODAY - timedelta(days=5), 30), (TODAY - timedelta(days=3), 20), (TODAY - timedelta(days=1), 7)):
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank) VALUES ($1, $2, 'B0MINE0001', $3, $3)",
                                 day, new, place)
    try:
        out = await call(shop.org, rk.get_tracker)
        r = next(x for x in out.products[0].phrases if x.phrase == new)
        assert (r.status, r.rank, r.rank_before, r.change) == ("ranked", 7, None, None)  # the reads 5 and 3 days ago (tracking day) are not shown
        assert [(p.captured_on, p.rank) for p in await call(shop.org, rk.get_history, shop.pid, new)] == [(TODAY - timedelta(days=1), 7)]
        assert out.new_phrases_on is False  # the paid read is seeded off
        theirs = await call(shop.other, rk.get_history, shop.other_pid, new)
        assert theirs == []  # another client that does not track it sees nothing
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", new)


async def test_rising_phrases_are_surging_google_keywords_then_amazons_related_searches_not_already_tracked(shop, admin_conn):
    for keyword, volume, change in ((f"cork yoga mat thick {shop.tag}", 5000, 80), (f"best {shop.mat}", 900, 35), (f"cheap {shop.mat}", 50, 300),
                                    (shop.block, 4000, 60)):
        await admin_conn.execute("INSERT INTO keyword_dynamics (captured_on, phrase, marketplace, keyword, search_volume, change_3m_pct) "
                                 "VALUES ($1, $2, 'google', $3, $4, $5)", TODAY, shop.mat, keyword, volume, change)
    for position, related in enumerate([f"cork yoga mat non slip {shop.tag}", f"best {shop.mat}"]):
        await admin_conn.execute("INSERT INTO amazon_related_searches (captured_on, phrase, related, position) VALUES ($1, $2, $3, $4)",
                                 TODAY, shop.mat, related, position)
    await call(shop.org, rk.track, rk.TrackIn(product_id=shop.pid, phrase=shop.block))
    try:
        rising = (await call(shop.org, rk.get_tracker)).rising[str(shop.pid)]
        assert [(r.phrase, r.source) for r in rising] == [
            (f"cork yoga mat thick {shop.tag}", "google"), (f"best {shop.mat}", "google"),  # surging, by growth; "cheap" is too small
            (f"cork yoga mat non slip {shop.tag}", "amazon"),  # Amazon's suggestion; "best ..." already listed; the tracked block is left out
        ]
        assert (await call(shop.other, rk.get_tracker)).rising == {}  # nothing of the first client
    finally:
        await admin_conn.execute("DELETE FROM keyword_dynamics WHERE phrase = $1", shop.mat)
        await admin_conn.execute("DELETE FROM amazon_related_searches WHERE phrase = $1", shop.mat)


async def test_only_tracked_phrases_the_collectors_do_not_already_search_are_published_and_without_an_organisation(shop, admin_conn):
    from app.tasks import client_keywords

    a, b = f"new phrase a {shop.tag}", f"new phrase b {shop.tag}"
    for org, pid, phrase in ((shop.org, shop.pid, a), (shop.org, shop.pid, shop.mat), (shop.other, shop.other_pid, b)):
        await admin_conn.execute("INSERT INTO tracked_keywords (organization_id, product_id, phrase) VALUES ($1, $2, $3)", org, pid, phrase)
    published = await client_keywords.publish_rank_phrases([shop.org, shop.other], seeds={shop.mat})
    rows = [r["phrase"] for r in await admin_conn.fetch("SELECT phrase FROM collector_rank_phrases ORDER BY rank")]
    assert published == 2 and rows == [a, b]  # round-robin across clients; the client's own product phrase is already searched
    columns = {r["column_name"] for r in await admin_conn.fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'collector_rank_phrases'")}
    assert columns == {"phrase", "rank", "updated_at"}  # no organisation, no product
    await admin_conn.execute("DELETE FROM collector_rank_phrases")
