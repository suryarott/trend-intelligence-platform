"""Amazon page 1 (app/page1.py): each check says where the client's listing stands against page 1 and what to change, a check is left out
rather than guessed, and the score is a weighted share of the checks made, never shown on fewer than two."""

from datetime import date

from app import page1 as p1
from app.listing_keywords import KeywordGap

DAY = date(2026, 12, 7)


def listing(asin, rank, price=20.0, rating=4.5, reviews=500, sold=None, offers=False, badge=False, title="cork yoga mat non slip"):
    return p1.Row(asin=asin, rank=rank, title=title, price=price, rating=rating, reviews=reviews, bought_past_month=sold, offers=offers,
                  best_seller=badge)


def page(n=10, **kw):
    return [listing(f"B0PAGE{i:04d}", i + 1, **kw) for i in range(n)]


def gap(term, missing, in_top):
    return KeywordGap(term=term, missing=missing, sources=["top_listings"], in_top_listings=in_top, search_volume=None, change_pct=None,
                      in_description=False)


def test_a_listing_behind_page_one_gets_the_changes_page_one_shares():
    own = listing("B0MINE0001", 34, price=30.0, rating=3.9, reviews=40)
    r = p1.benchmark("cork yoga mat", DAY, own, 34, 54, page(), [gap("non slip", ["non", "slip"], 8), gap("tpe", ["tpe"], 2)], sponsored=8)
    checks = {c.key: c for c in r.checks}
    assert not r.on_page1 and r.page1_listings == 10
    assert checks["title"].met is False and "Add “non slip” to the title: 8 of the top 10" in checks["title"].action
    assert "tpe" not in checks["title"].action  # only 2 of 10 titles use it: not something page 1 shares
    assert checks["price"].action == "Your price is 50% above page 1's median (20.00)."
    assert checks["rating"].met is False and checks["reviews"].met is False
    assert r.score == 0
    assert any("8 sponsored slots" in c for c in r.context)


def test_a_listing_level_with_page_one_scores_full_and_gets_no_actions():
    own = listing("B0MINE0001", 3)
    r = p1.benchmark("cork yoga mat", DAY, own, 3, 54, page(), [], sponsored=2)
    assert r.on_page1 and r.score == 100 and all(c.met and c.action is None for c in r.checks)
    assert not any("sponsored" in c for c in r.context)


def test_the_score_weighs_the_checks_made_and_is_withheld_on_too_few():
    own = listing("B0MINE0001", 30, price=20.0, rating=3.0, reviews=900)
    r = p1.benchmark("mat", DAY, own, 30, 54, page(), [], 0)
    assert r.score == 80  # title 40 + price 20 + reviews 20 met, rating 20 missed
    unknown = p1.Row(asin="B0MINE0001", title="mat")  # no price, rating or reviews read
    assert p1.benchmark("mat", DAY, unknown, None, 54, page(), [], 0).score is None


def test_title_advice_names_each_missing_word_once():
    gaps = [gap("cork yoga", ["yoga"], 10), gap("mat non", ["non"], 10), gap("non", ["non"], 10), gap("non slip", ["non", "slip"], 10),
            gap("slip", ["slip"], 10), gap("yoga", ["yoga"], 10)]
    assert [g.term for g in p1.title_actions(gaps)] == ["non slip", "cork yoga"]


def test_a_mixed_page_one_gets_no_price_advice():
    mixed = page(5, price=10.0) + page(5, price=80.0)
    r = p1.benchmark("mat", DAY, listing("B0MINE0001", 40, price=60.0), 40, 54, mixed, [], 0)
    assert "price" not in {c.key for c in r.checks}


def test_deals_and_badges_are_context_not_score():
    r = p1.benchmark("mat", DAY, listing("B0MINE0001", 40), 40, 54, page(offers=True, badge=True, sold=300), [], 0)
    assert any("10 of 10 page-1 listings show a coupon" in c for c in r.context)
    assert any("Best Seller" in c for c in r.context) and any("300+ a month" in c for c in r.context)
    assert {c.key for c in r.checks} == {"title", "price", "rating", "reviews"}


def test_an_unread_phrase_or_an_unseen_listing_says_so():
    assert p1.benchmark("mat", None, None, None, None, [], [], 0).note == "This phrase has not been read yet."
    unseen = p1.benchmark("mat", DAY, None, None, 54, page(), [], 0)
    assert unseen.score is None and unseen.checks == [] and "not seen" in unseen.note


# --- the endpoints (database) ------------------------------------------------------------------------------------------------------------

import json  # noqa: E402
import uuid  # noqa: E402
from datetime import timedelta  # noqa: E402

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from app.auth.dependencies import CurrentUser  # noqa: E402
from app.db import fresh_worker_session, set_tenant  # noqa: E402
from app.routers import rank_tracker as rk  # noqa: E402

TODAY = date.today()


@pytest.fixture
async def mats(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    phrase, secret = f"cork yoga mat {tag}", f"secret mat {tag}"
    org, other = await make_org(), await make_org()
    user = await admin_conn.fetchval("INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_admin'), $2) "
                                     "RETURNING id", org, f"p1-{tag}@test.invalid")

    async def product(o, name, ph, sku):
        return await admin_conn.fetchval("INSERT INTO products (organization_id, name, sku, source, status, attributes, description) "
                                         "VALUES ($1, $2, $3, 'manual', 'active', $4::jsonb, 'thick cork') RETURNING id",
                                         o, name, sku, json.dumps({"search_query": [ph]}))

    pid = await product(org, "Cork Mat", phrase, "B0MINE0001")
    other_pid = await product(other, "Their Mat", secret, "B0THEIRS01")
    rows = [(f"B0PAGE{i:04d}", i, f"cork yoga mat non slip {i}", 20.0, 4.5, 500) for i in range(1, 11)]
    rows.append(("B0MINE0001", 30, "cork mat", 30.0, 3.9, 40))
    for asin, place, title, price, rating, reviews in rows:
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank, title, price, rating, reviews) "
                                 "VALUES ($1, $2, $3, $4, $4, $5, $6::float8, $7::float8, $8)", TODAY, phrase, asin, place, title, price, rating, reviews)
    await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank, title) VALUES ($1, $2, 'B0X0000001', 1, 1, 'x')",
                             TODAY, secret)
    yield type("Mats", (), dict(org=org, other=other, user=user, pid=pid, other_pid=other_pid, phrase=phrase, secret=secret))
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", [phrase, secret])


async def call(org, fn, *args, user=None, role="client_admin"):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, CurrentUser(user_id=user or uuid.uuid4(), organization_id=org, role=role), db)


async def test_the_page1_report_reads_the_newest_search_and_never_another_clients_phrase(mats):
    r = await call(mats.org, rk.get_page1, mats.pid, mats.phrase.upper())
    assert (r.rank, r.on_page1, r.page1_listings, r.captured_on) == (30, False, 10, TODAY)
    checks = {c.key: c for c in r.checks}
    assert checks["title"].met is False and "non slip" in checks["title"].action
    assert (checks["price"].page1, checks["rating"].met, checks["reviews"].met) == (20.0, False, False)
    secret = await call(mats.org, rk.get_page1, mats.pid, mats.secret)  # read, but another client's phrase
    assert (secret.captured_on, secret.page1_listings) == (None, 0)
    with pytest.raises(HTTPException) as e:
        await call(mats.org, rk.get_page1, mats.other_pid, mats.secret)
    assert e.value.status_code == 404


async def test_listing_changes_are_editor_only_dated_and_private(mats):
    made = await call(mats.org, rk.add_change, rk.ChangeIn(product_id=mats.pid, changed_on=TODAY, what="title", note=" added non slip "),
                      user=mats.user)
    assert (made.what, made.note) == ("title", "added non slip")
    with pytest.raises(HTTPException) as e:
        await call(mats.org, rk.add_change, rk.ChangeIn(product_id=mats.pid, changed_on=TODAY + timedelta(days=1), what="price"), user=mats.user)
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        await call(mats.org, rk.add_change, rk.ChangeIn(product_id=mats.other_pid, changed_on=TODAY, what="price"), user=mats.user)
    assert e.value.status_code == 404
    assert [c.id for c in await call(mats.org, rk.list_changes, mats.pid)] == [made.id]
    assert await call(mats.other, rk.list_changes, mats.pid) == []  # RLS: nothing of the first client
    with pytest.raises(HTTPException) as e:
        await call(mats.other, rk.remove_change, uuid.UUID(made.id))
    assert e.value.status_code == 404
    await call(mats.org, rk.remove_change, uuid.UUID(made.id))
    assert await call(mats.org, rk.list_changes, mats.pid) == []
