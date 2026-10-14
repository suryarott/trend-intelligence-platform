"""Discovery page: the rising searches under a client's own phrases (and only theirs), newest growth,
days seen, what a search adds to the phrase, and which signals are left out."""

import json
import uuid
from datetime import date

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import discovery as discovery_router

DASH = "—"


def rising_text(query, seed, growth):
    return f'"{query}" is a rising search query related to "{seed}" (Google Trends, US) {DASH} up {growth}% relative to the prior period.'


async def add_product(admin_conn, org, phrase, *, name="P", status="active", description=None):
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status, description, attributes) VALUES ($1, $2, 'manual', $3, $4, $5::jsonb)",
        org, name, status, description, json.dumps({"search_query": [phrase]}))


async def add_signal(admin_conn, tag, phrase, query, growth, *, days_ago=0, spam=False, text=None, seed_column=None, observed=True):
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, query, observed_at) "
        "VALUES ('google_trends', $1, $2, 'en', $3, $4, CASE WHEN $6 THEN now() - make_interval(days => $5) END)",  # older rows have no observed_at
        f"disc-{tag}-{uuid.uuid4().hex[:6]}", text or rising_text(query, phrase, growth), spam, seed_column or phrase, days_ago, observed)


async def read(org):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        user = CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin")
        return await discovery_router.discovery(user, db)


async def test_each_client_sees_only_the_searches_under_their_own_phrases(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    mine, theirs = await make_org(), await make_org()
    await add_product(admin_conn, mine, f"yoga mat {tag}", name="Cork Yoga Mat")
    await add_product(admin_conn, theirs, f"cricket bat {tag}")
    await add_signal(admin_conn, tag, f"yoga mat {tag}", f"yoga mat {tag} for kids", 200, observed=False)  # no observed_at: its ingested time counts
    await add_signal(admin_conn, tag, f"cricket bat {tag}", f"junior cricket bat {tag}", 90)
    try:
        out = await read(mine)
        assert [(d.phrase, d.kind, d.products, [s.query for s in d.searches]) for d in out.phrases] == [
            (f"yoga mat {tag}", "product", ["Cork Yoga Mat"], [f"yoga mat {tag} for kids"])]
        assert out.tracked == 1
        assert [s.query for d in (await read(theirs)).phrases for s in d.searches] == [f"junior cricket bat {tag}"]
        assert (await read(await make_org())).phrases == []  # no products: nothing to look under
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def test_days_seen_newest_growth_and_the_signals_that_are_left_out(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org, phrase = await make_org(), f"dog bed {tag}"
    await add_product(admin_conn, org, phrase)
    await add_signal(admin_conn, tag, phrase, f"orthopedic dog bed {tag}", 100, days_ago=3)
    await add_signal(admin_conn, tag, phrase, f"orthopedic dog bed {tag}", 300, days_ago=0)
    await add_signal(admin_conn, tag, phrase, f"junk {tag}", 9000, spam=True)  # dropped by the relevance filter
    await add_signal(admin_conn, tag, phrase, f"old {tag}", 500, days_ago=30)  # outside the 14 days
    await add_signal(admin_conn, tag, phrase, "x", 0, text=f'Search interest in "{phrase}" is at 42/100 relative to its own trailing 7 days (Google Trends, US).')
    await add_signal(admin_conn, tag, phrase, f"other phrase {tag}", 400, text=rising_text(f"other phrase {tag}", "something else", 400))  # text names another phrase
    try:
        (entry,) = (await read(org)).phrases
        (search,) = entry.searches
        assert (search.query, search.growth_pct, search.days_seen) == (f"orthopedic dog bed {tag}", 300, 2)  # newest day's growth
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def test_what_a_search_adds_and_whether_the_catalogue_already_says_it(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org, phrase = await make_org(), f"yoga mat {tag}"
    await add_product(admin_conn, org, phrase, name="Cork Yoga Mat", description="Eco friendly cork mat, non-slip.")
    for query in (f"best eco friendly yoga mat {tag}", f"extra thick yoga mat {tag}", f"yoga mats {tag}", f"yoga mat gift sets {tag}", "alo"):
        await add_signal(admin_conn, tag, phrase, query, 150)
    try:
        (entry,) = (await read(org)).phrases
        found = {s.query: (s.new_words, s.in_catalogue) for s in entry.searches}
        assert {s.query: s.shares_words for s in entry.searches} == {q: q != "alo" for q in found}  # "alo" is a brand: no word of the phrase
        assert found == {
            f"best eco friendly yoga mat {tag}": (["eco", "friendly"], True),  # "best" is filler; the product text says eco friendly
            f"extra thick yoga mat {tag}": (["extra", "thick"], False),
            f"yoga mats {tag}": ([], False),  # a plural of the phrase adds nothing
            f"yoga mat gift sets {tag}": (["gift", "sets"], False),  # shown as typed, not stemmed ("set")
            "alo": (["alo"], False),
        }
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def test_market_ideas_are_listed_after_own_products_and_a_shared_phrase_counts_as_own(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org = await make_org()
    await add_product(admin_conn, org, f"creatine {tag}", name="Creatine idea", status="watchlist")
    await add_product(admin_conn, org, f"yoga mat {tag}", name="Yoga mat")
    await add_product(admin_conn, org, f"yoga mat {tag}", name="Idea twin", status="watchlist")
    await add_signal(admin_conn, tag, f"creatine {tag}", f"creatine gummies {tag}", 9000)  # the biggest, yet listed last
    await add_signal(admin_conn, tag, f"yoga mat {tag}", f"cork yoga mat {tag}", 120)
    try:
        out = await read(org)
        assert [(d.phrase, d.kind, d.products) for d in out.phrases] == [
            (f"yoga mat {tag}", "product", ["Idea twin", "Yoga mat"]), (f"creatine {tag}", "idea", ["Creatine idea"])]
        assert out.tracked == 2
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def test_only_the_products_under_the_phrase_count_as_already_saying_it(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org, phrase = await make_org(), f"yoga mat {tag}"
    await add_product(admin_conn, org, phrase, name="Yoga mat")
    await add_product(admin_conn, org, f"water bottle {tag}", name="Cork water bottle", description="Cork sleeve.")  # a different phrase
    await add_signal(admin_conn, tag, phrase, f"cork yoga mat {tag}", 120)
    try:
        (entry,) = (await read(org)).phrases
        assert [(s.new_words, s.in_catalogue) for s in entry.searches] == [(["cork"], False)]
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def test_a_market_ideas_own_description_does_not_count_as_the_clients_catalogue(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org, phrase = await make_org(), f"yoga mat {tag}"
    await add_product(admin_conn, org, phrase, name="Yoga mat")  # says nothing about cork
    await add_product(admin_conn, org, f"cork mat {tag}", name="Cork idea", status="watchlist", description="Natural cork mat.")
    await add_signal(admin_conn, tag, phrase, f"cork yoga mat {tag}", 120)
    try:
        (entry,) = (await read(org)).phrases
        assert [(s.new_words, s.in_catalogue) for s in entry.searches] == [(["cork"], False)]
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def test_a_phrase_shows_at_most_eight_searches_strongest_first(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org, phrase = await make_org(), f"hiking shorts {tag}"
    await add_product(admin_conn, org, phrase)
    for i in range(12):
        await add_signal(admin_conn, tag, phrase, f"hiking shorts model {i} {tag}", 100 + i)
    try:
        (entry,) = (await read(org)).phrases
        assert [s.growth_pct for s in entry.searches] == [111, 110, 109, 108, 107, 106, 105, 104]
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")


async def add_snapshot(admin_conn, phrase, day_offset, listings):
    for asin, bought, reviews in listings:
        await admin_conn.execute(
            "INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, title, price, rating, reviews, bought_past_month) "
            "VALUES (current_date - $2::int, $1, $3, 1, $4, 19.99, 4.5, $5, $6)", phrase, day_offset, asin, f"Listing {asin}", reviews, bought)


FIELD = [(f"F{i}", sales, 5000) for i, sales in enumerate([1000, 1000, 1000, 2000, 3000, 3000, 4000, 5000, 6000, 7000])]


async def test_fast_sellers_come_from_the_phrases_newest_snapshot_with_last_weeks_figure_and_only_for_the_clients_own_phrases(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    mine, theirs = await make_org(), await make_org()
    phrase, sparse = f"resistance bands {tag}", f"rare thing {tag}"
    await add_product(admin_conn, mine, phrase)
    await add_product(admin_conn, mine, sparse)
    await add_product(admin_conn, theirs, f"cricket bat {tag}")
    await add_snapshot(admin_conn, phrase, 7, FIELD + [("NEW", 1000, 100)])  # a week ago NEW sold 1,000
    await add_snapshot(admin_conn, phrase, 0, FIELD + [("NEW", 4000, 200)])
    await add_snapshot(admin_conn, sparse, 0, FIELD[:5])  # too few listings to know what a typical one sells
    try:
        out = await read(mine)
        by_phrase = {d.phrase: d for d in out.phrases}  # listed although nothing is rising under it
        assert set(by_phrase) == {phrase, sparse}
        entry = by_phrase[phrase]
        assert (entry.phrase, entry.searches, entry.amazon_checked) == (phrase, [], date.today())
        # the sparse phrase shows its Amazon results, but too few listings to call any of them a fast seller
        assert by_phrase[sparse].fast_sellers == [] and len(by_phrase[sparse].marketplace_products) == 5
        fast = {f.asin for f in entry.fast_sellers}  # at most 8 listings are shown; each says whether it is a fast seller
        assert len(entry.marketplace_products) == 8
        assert all(p.fast_seller == (p.asin in fast) for p in entry.marketplace_products)
        first = entry.fast_sellers[0]
        assert (first.asin, first.bought_past_month, first.bought_before, first.reviews, first.price) == ("NEW", 4000, 1000, 200, 19.99)
        assert first.url == "https://www.amazon.com/dp/NEW" and len(entry.fast_sellers) == 3
        assert (await read(theirs)).phrases == []  # another client's phrases do not show them mine
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase LIKE $1", f"%{tag}")


async def test_a_snapshot_less_than_five_days_older_is_not_used_for_the_earlier_figure(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    org, phrase = await make_org(), f"dog bed {tag}"
    await add_product(admin_conn, org, phrase)
    await add_snapshot(admin_conn, phrase, 3, FIELD + [("NEW", 1000, 100)])  # only 3 days older
    await add_snapshot(admin_conn, phrase, 0, FIELD + [("NEW", 4000, 200)])
    try:
        (entry,) = (await read(org)).phrases
        assert entry.fast_sellers[0].asin == "NEW" and entry.fast_sellers[0].bought_before is None
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase LIKE $1", f"%{tag}")
