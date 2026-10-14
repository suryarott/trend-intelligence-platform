"""Discover page, creators: who posts about a client's product phrases (and only theirs), the roster's search hits that
can be trusted as that creator, product phrases taken from roster posts with their evidence, and the client's watch list."""

import json
import uuid

import pytest
from fastapi import HTTPException

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import discovery as discovery_router

ROSTER = discovery_router.CREATOR_ROSTER_VERSION


async def add_product(admin_conn, org, phrase, name):
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, 'manual', 'active', $3::jsonb)",
        org, name, json.dumps({"search_query": [phrase]}))


async def add_post(admin_conn, tag, source, text, url, query, *, followers=None, views=None, engagement=None, roster=False):
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, query, url, metrics, engagement, published_at, observed_at, "
        "query_set_version) VALUES ($1, $2, $3, 'en', false, $4, $5, $6::jsonb, $7, now(), now(), $8)",
        source, f"cr-{tag}-{uuid.uuid4().hex[:6]}", text, query, url, json.dumps({"followers": followers, "views": views}), engagement,
        ROSTER if roster else None)


def user(org):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin")


async def creators(org):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await discovery_router.creator_discovery(user(org), db)


async def follow(org, **payload):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await discovery_router.follow_creator(discovery_router.CreatorFollowRequest(**payload), user(org), db)


async def unfollow(org, platform, key):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await discovery_router.unfollow_creator(platform, key, user(org), db)


@pytest.fixture
async def cleanup(admin_conn):
    tags = []
    yield tags
    for tag in tags:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"cr-{tag}-%")


async def test_creators_posting_about_the_clients_phrases_with_their_numbers_and_only_for_that_client(admin_conn, make_org, cleanup):
    tag = uuid.uuid4().hex[:6]
    cleanup.append(tag)
    mine, theirs = await make_org(), await make_org()
    phrase = f"yoga mat {tag}"
    await add_product(admin_conn, mine, phrase, "Cork Yoga Mat")
    await add_post(admin_conn, tag, "apify_tiktok", "TikTok: my new mat", f"https://www.tiktok.com/@yogi_{tag}/video/1", phrase,
                   followers=5000, views=100, engagement=50)
    await add_post(admin_conn, tag, "apify_youtube", f"YouTube (Mat Reviews {tag}): Best mats of the year", f"https://youtu.be/{tag}", phrase,
                   followers=9000, views=2000, engagement=80)
    await add_post(admin_conn, tag, "apify_tiktok", "TikTok: no handle in this address", "https://www.tiktok.com/video/2", phrase)

    out = await creators(mine)
    found = [c for c in out.creators if tag in c.creator]
    assert [(c.platform, c.creator) for c in found] == [("YouTube", f"Mat Reviews {tag}"), ("TikTok", f"@yogi_{tag}")]  # largest audience first
    youtube, tiktok = found
    assert (tiktok.handle, tiktok.profile_url, tiktok.creator_key) == (f"yogi_{tag}", f"https://www.tiktok.com/@yogi_{tag}", f"yogi_{tag}")
    assert (tiktok.post_text, tiktok.followers, tiktok.views, tiktok.engagement, tiktok.posts_seen) == ("my new mat", 5000, 100, 50, 1)
    assert youtube.products == ["Cork Yoga Mat"] and youtube.post_text == "Best mats of the year" and youtube.profile_url is None
    assert not any(tag in c.creator for c in (await creators(theirs)).creators)  # not their phrase


async def test_roster_hits_count_only_when_the_creator_can_be_trusted_and_their_product_mentions_come_with_evidence(admin_conn, make_org, cleanup):
    tag = uuid.uuid4().hex[:6]
    cleanup.append(tag)
    org = await make_org()
    await add_product(admin_conn, org, f"desk {tag}", f"Standing Desk {tag}")
    name = f"Gadget Guy {tag}"
    await add_post(admin_conn, tag, "apify_youtube", f"YouTube ({name}): I tested the folding laptop stand {tag} for a week",
                   f"https://youtu.be/a{tag}", name, views=900, roster=True)
    await add_post(admin_conn, tag, "apify_youtube", f"YouTube (Someone Else {tag}): reviewing standing desk {tag}", f"https://youtu.be/b{tag}", name,
                   roster=True)  # a channel that is not the name searched for
    await add_post(admin_conn, tag, "apify_tiktok", f"TikTok: unboxing my ring light {tag}", f"https://www.tiktok.com/@fan_{tag}/video/3", name,
                   roster=True)  # TikTok search hits for a name can be anyone's account

    out = await creators(org)
    assert [c.creator for c in out.creators if tag in c.creator] == [name]
    leads = {lead.product_phrase.casefold(): lead for lead in out.product_leads if tag in lead.product_phrase.casefold()}  # shown in title case
    assert set(leads) == {f"folding laptop stand {tag}", f"ring light {tag}"}  # "Standing Desk" is in the catalogue already
    evidence = leads[f"folding laptop stand {tag}"].evidence[0]
    assert (evidence.creator, evidence.post_url, evidence.views, evidence.search_query) == (name, f"https://youtu.be/a{tag}", 900, name)


async def test_a_followed_creator_stays_listed_for_that_client_only_and_tiktok_needs_a_profile_address(make_org):
    tag = uuid.uuid4().hex[:6]
    mine, theirs = await make_org(), await make_org()
    with pytest.raises(HTTPException) as refused:
        await follow(mine, platform="TikTok", creator_key=f"@Shop_{tag}", creator_name=f"@shop_{tag}", profile_url="https://evil.example/@x")
    assert refused.value.status_code == 422

    saved = await follow(mine, platform="TikTok", creator_key=f"@Shop_{tag}", creator_name=f"@shop_{tag}",
                         profile_url=f"https://www.tiktok.com/@shop_{tag}")
    assert saved.creator_key == f"shop_{tag}"  # "@" dropped, lower case
    await follow(mine, platform="TikTok", creator_key=f"shop_{tag}", creator_name=f"@shop_{tag}",
                 profile_url=f"https://www.tiktok.com/@shop_{tag}")  # saving again keeps one row

    listed = [c for c in (await creators(mine)).creators if c.creator_key == f"shop_{tag}"]
    assert len(listed) == 1 and listed[0].followed and listed[0].posts_seen == 0 and listed[0].profile_url == f"https://www.tiktok.com/@shop_{tag}"
    assert not any(c.creator_key == f"shop_{tag}" for c in (await creators(theirs)).creators)

    await unfollow(mine, "TikTok", f"@SHOP_{tag}")
    assert not any(c.creator_key == f"shop_{tag}" for c in (await creators(mine)).creators)


@pytest.mark.parametrize("text, phrases", [
    ("I tested the Ninja Creami for a month", ["Ninja Creami"]),  # stops at "for"
    ("Unboxing my 8-in-1 laptop stand docking station. #ASMR", ["8-in-1 laptop stand docking station"]),
    ("Obsessed with my new lamp and the shelf", ["new lamp"]),  # stops at "and"
    ("I love it", []),  # a stop word is not a product
    ("bought the thing", []),
    ("Reviewing the AirPods Pro, then using the AirPods Pro again", ["AirPods Pro", "AirPods Pro again"]),
    ("No cue words here at all", []),
])
def test_product_phrases_are_the_words_after_a_review_use_or_purchase_cue(text, phrases):
    assert discovery_router._product_phrases_from_post(text) == phrases
