"""Discover page, "Taking off": the client's phrases by measured weekly hashtag growth, with the Amazon listing whose sales grew most."""

import json
import uuid

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import discovery as discovery_router


async def add_product(admin_conn, org, phrase, name, status="active"):
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, 'manual', $3, $4::jsonb)",
        org, name, status, json.dumps({"search_query": [phrase]}))


async def add_count(admin_conn, phrase, platform, posts, days_ago):
    await admin_conn.execute(
        "INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES ($1, $2, $3, current_date - $4::int)",
        platform, phrase.replace(" ", ""), posts, days_ago)


async def add_listings(admin_conn, phrase, days_ago, listings):
    for asin, bought in listings:
        await admin_conn.execute(
            "INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, title, price, rating, reviews, bought_past_month) "
            "VALUES (current_date - $2::int, $1, $3, 1, $5, 9.99, 4.5, 20, $4)", phrase, days_ago, asin, bought, f"Listing {asin}")


async def viral(org):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await discovery_router.viral_products(CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db)


async def test_phrases_ranked_by_weekly_hashtag_growth_with_the_amazon_listing_selling_more(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    mine, theirs = await make_org(), await make_org()
    fast, slow, counted_once, quiet = (f"{w} {tag}" for w in ("dogbed", "catbowl", "lamp", "mug"))
    await add_product(admin_conn, mine, fast, "Dog Bed")
    await add_product(admin_conn, mine, slow, "Cat Bowl idea", status="watchlist")
    await add_product(admin_conn, mine, counted_once, "Lamp")
    await add_product(admin_conn, mine, quiet, "Mug")
    await add_product(admin_conn, theirs, f"cricket {tag}", "Bat")
    await add_count(admin_conn, fast, "tiktok", 1000, 7)
    await add_count(admin_conn, fast, "tiktok", 1300, 0)  # +30% in a week
    await add_count(admin_conn, slow, "instagram", 1000, 7)
    await add_count(admin_conn, slow, "instagram", 1050, 0)  # +5%
    await add_count(admin_conn, counted_once, "tiktok", 500, 0)
    # ten listings so a typical one is known; A sells more than a week ago, B the same
    field = [(f"F{i}", 100) for i in range(8)]
    await add_listings(admin_conn, slow, 7, field + [("A", 1000), ("B", 3000)])
    await add_listings(admin_conn, slow, 0, field + [("A", 4000), ("B", 3000)])
    try:
        out = await viral(mine)
        assert out.tracked == 4
        # one count measures no growth yet, and the quiet phrase has nothing at all: both left out
        assert [v.phrase for v in out.products] == [fast, slow]
        first, second = out.products
        assert first.kind == "product" and first.social_growth_pct == {"tiktok": 30.0} and first.amazon is None
        assert second.kind == "idea" and second.social_growth_pct == {"instagram": 5.0}
        assert (second.amazon.asin, second.amazon.bought_before, second.amazon.bought_past_month) == ("A", 1000, 4000)
        assert (await viral(theirs)).products == []  # another client's phrases are not mine
    finally:
        await admin_conn.execute("DELETE FROM social_hashtag_counters WHERE hashtag LIKE $1", f"%{tag}")
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase LIKE $1", f"%{tag}")
