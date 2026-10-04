"""News page: which articles mention a client's own products (and only theirs), and that
old articles are left out."""

import json
import uuid

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import news as news_router
from app.routers.news import mentioned


def test_phrase_match_is_whole_phrase_case_insensitive_and_allows_a_plural():
    keywords = ["dog bed", "usb c cable", "slide"]
    assert mentioned("Why Dog Beds are the new pet-care hit", keywords) == ["dog bed"]
    assert mentioned("A USB C cable recall", keywords) == ["usb c cable"]
    assert mentioned("Sales slide again", keywords) == ["slide"]  # generic words match: the documented limit
    assert mentioned("dogbed brand, bedding for dogs", keywords) == []  # not a whole phrase


async def test_articles_in_a_category_the_client_sells_are_for_them(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    source = f"News {tag}"
    shoes, pets, nothing = await make_org(), await make_org(), await make_org()
    for org, category in ((shoes, "footwear"), (pets, "pet_supplies")):
        await admin_conn.execute(
            "INSERT INTO products (organization_id, name, source, status, category) VALUES ($1, 'P', 'manual', 'active', $2)",
            org, category)
    for title, categories in ((f"Hoka {tag}", ["footwear", "fitness_wellness"]), (f"Rates {tag}", []), (f"Untagged {tag}", None)):
        await admin_conn.execute(
            "INSERT INTO news_articles (source, title, url, published_at, categories) VALUES ($1, $2, $3, now(), $4)",
            source, title, f"https://e.com/{tag}/{title}", categories)

    async def read(org):
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            user = CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin")
            return {a.title: (a.categories, a.matched_categories, a.for_you) for a in await news_router.list_news(user, db) if a.source == source}

    try:
        assert await read(shoes) == {
            f"Hoka {tag}": (["footwear", "fitness_wellness"], ["footwear"], True),
            f"Rates {tag}": ([], [], False), f"Untagged {tag}": ([], [], False)}
        assert (await read(pets))[f"Hoka {tag}"] == (["footwear", "fitness_wellness"], [], False)  # a different category: not for them
        assert (await read(nothing))[f"Hoka {tag}"][2] is False  # no products yet: nothing is "for them"
    finally:
        await admin_conn.execute("DELETE FROM news_articles WHERE source = $1", source)


async def test_each_client_sees_only_their_own_mentions_and_old_articles_are_dropped(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    source = f"News {tag}"
    mine, theirs = await make_org(), await make_org()
    for org, phrase in ((mine, f"cricket bat {tag}"), (theirs, f"yoga mat {tag}")):
        await admin_conn.execute(
            "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'P', 'manual', 'active', $2::jsonb)",
            org, json.dumps({"search_query": [phrase]}))
    for title, days_old in ((f"Cricket bat {tag} sales rise", 1), (f"Yoga mat {tag} demand grows", 2), (f"Cricket bat {tag} old story", 90)):
        await admin_conn.execute(
            "INSERT INTO news_articles (source, title, url, published_at) VALUES ($1, $2, $3, now() - make_interval(days => $4))",
            source, title, f"https://e.com/{tag}/{days_old}", days_old)

    async def read(org):
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            user = CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin")
            return {a.title: a.mentions for a in await news_router.list_news(user, db) if a.source == source}

    try:
        assert await read(mine) == {f"Cricket bat {tag} sales rise": [f"cricket bat {tag}"], f"Yoga mat {tag} demand grows": []}
        assert await read(theirs) == {f"Cricket bat {tag} sales rise": [], f"Yoga mat {tag} demand grows": [f"yoga mat {tag}"]}
        # the 90-day-old article is in neither view
    finally:
        await admin_conn.execute("DELETE FROM news_articles WHERE source = $1", source)
