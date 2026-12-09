"""Google rank tracker (app/google_ranks.py and its use in the rank tracker): the client's website is matched on its domain and subdomains
only, its place and the week's change are worked out like the Amazon rank, events are kept per phrase and worded for the website, and
nothing of another client leaks: not its phrases, and not a phrase's reads from before a client started tracking it."""

import json
import uuid
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from app import google_ranks as gr
from app import rank_tracking as rt
from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.models import RankEvent
from app.routers import organizations as orgs
from app.routers import rank_tracker as rk
from app.tasks import rank_events

TODAY = date.today()


@pytest.mark.parametrize("raw,domain", [
    ("example.com", "example.com"), ("https://www.Example.com/shop?x=1", "example.com"), ("http://shop.example.co.uk:8080", "shop.example.co.uk"),
    ("  WWW.example.com.  ", "example.com"), ("localhost", None), ("me@example.com", None), ("not a site", None), ("", None), (None, None),
    ("javascript:alert(1)", None),
])
def test_a_website_is_kept_as_its_domain(raw, domain):
    assert gr.normalize_domain(raw) == domain


def test_the_site_matches_its_own_domain_and_subdomains_only():
    assert gr.matches("example.com", "example.com") and gr.matches("www.example.com", "example.com") and gr.matches("shop.example.com", "example.com")
    assert not gr.matches("example.com.evil.net", "example.com") and not gr.matches("notexample.com", "example.com")


def reading(*domains, depth=30, features=()):
    return gr.Reading(depth=depth, results=[{"rank": i, "position": i + 2, "domain": d, "url": f"https://{d}/x", "title": d}
                                            for i, d in enumerate(domains, 1) if d], features=list(features))


def test_the_best_place_and_the_weeks_change_are_worked_out_and_missing_is_not_rank_0():
    old, new = TODAY - timedelta(days=7), TODAY
    g = gr.google_rank({old: reading("a.com", "b.com", "c.com", "example.com"), new: reading("a.com", "shop.example.com", "example.com",
                                                                                             features=["ai_overview"])}, "example.com", 6)
    assert (g.status, g.rank, g.position, g.url, g.rank_before, g.change, g.features) == ("ranked", 2, 4, "https://shop.example.com/x", 4, 2, ["ai_overview"])
    gone = gr.google_rank({old: reading("example.com"), new: reading("a.com")}, "example.com", 6)
    assert (gone.status, gone.rank, gone.depth, gone.rank_before, gone.change) == ("not_found", None, 30, 1, None)
    assert gr.google_rank({}, "example.com", 6) is None


@pytest.mark.parametrize("ranks,kinds", [
    ((14, 8), ["moved_up", "entered_top10"]),  # Google's page 1 is its top 10
    ((30, 14), ["moved_up"]),  # places 11-16 are not page 1 on Google: no entered_page1
    ((None, 5), ["found"]), ((5, None), ["dropped_out"]),
])
def test_google_events_follow_the_amazon_rules_with_page_one_at_ten(ranks, kinds):
    def at(place):  # the site at `place`, or not in the results
        return reading(*(["x.com"] * (place - 1) + ["example.com"])) if place else reading("a.com")

    before, now = ranks
    days = {TODAY - timedelta(days=7): at(before), TODAY: at(now)}
    assert rt.event_kinds(gr.google_rank(days, "example.com", 6), page1=None) == kinds


def test_a_google_event_names_the_website_not_the_product():
    ev = RankEvent(phrase="cork mat", kind="moved_up", rank=3, rank_before=9, surface="google", depth=30)
    assert rank_events.headline("Cork Mat", ev, "example.com") == "example.com moved up 6 places under “cork mat” on Google: #3 (was #9)"
    amazon = RankEvent(phrase="cork mat", kind="found", rank=3, surface="amazon")
    assert rank_events.headline("Cork Mat", amazon, "example.com") == "Cork Mat is back in Amazon's results under “cork mat”: #3"


def test_the_website_setting_takes_a_link_or_a_domain_and_blank_clears_it():
    assert orgs.OrganizationUpdateRequest(website_domain="https://www.example.com/shop").website_domain == "example.com"
    assert orgs.OrganizationUpdateRequest(website_domain="  ").website_domain is None
    with pytest.raises(ValidationError):
        orgs.OrganizationUpdateRequest(website_domain="my shop")


# --- the database -----------------------------------------------------------------------------------------------------------------------


@pytest.fixture
async def site(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    mat, secret = f"cork yoga mat {tag}", f"secret mat {tag}"
    org, other = await make_org(), await make_org()
    await admin_conn.execute("UPDATE organizations SET website_domain = 'example.com' WHERE id = $1", org)

    async def product(o, name, phrase, sku):
        return await admin_conn.fetchval("INSERT INTO products (organization_id, name, sku, source, status, attributes) VALUES ($1, $2, $3, 'manual', 'active', $4::jsonb) RETURNING id",
                                         o, name, sku, json.dumps({"search_query": [phrase]}))

    pid = await product(org, "Cork Mat", mat, "B0MINE0001")
    pid2 = await product(org, "Cork Mat Large", mat, "B0MINE0002")  # the same phrase: one Google event, not two
    other_pid = await product(other, "Their Mat", secret, "B0THEIRS01")
    for day, phrase, domains in ((TODAY - timedelta(days=7), mat, ["a.com"] * 11 + ["example.com"]), (TODAY, mat, ["a.com", "b.com", "www.example.com"]),
                                 (TODAY, secret, ["example.com"])):
        results = [{"rank": i, "position": i, "domain": d, "url": f"https://{d}/{i}", "title": f"{d} {i}"} for i, d in enumerate(domains, 1)]
        await admin_conn.execute("INSERT INTO google_serp_snapshots (captured_on, phrase, depth, results, features) VALUES ($1, $2, 30, $3::jsonb, $4)",
                                 day, phrase, json.dumps(results), ["ai_overview"])
    yield type("Site", (), dict(org=org, other=other, pid=pid, pid2=pid2, other_pid=other_pid, mat=mat, secret=secret))
    await admin_conn.execute("DELETE FROM google_serp_snapshots WHERE phrase = ANY($1)", [mat, secret])
    await admin_conn.execute("DELETE FROM collector_google_phrases")


async def call(org, fn, *args, role="client_admin"):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, CurrentUser(user_id=uuid.uuid4(), organization_id=org, role=role), db)


async def test_the_tracker_shows_the_websites_google_place_and_never_another_clients_phrase(site):
    out = await call(site.org, rk.get_tracker)
    assert (out.website, out.google_on) == ("example.com", False)  # the paid read is seeded off
    g = next(r for p in out.products for r in p.phrases if r.phrase == site.mat).google
    assert (g.status, g.rank, g.rank_before, g.change, g.features) == ("ranked", 3, 12, 9, ["ai_overview"])
    top = await call(site.org, rk.get_google_top, site.mat.upper())
    assert [(r.rank, r.domain, r.mine) for r in top.results] == [(1, "a.com", False), (2, "b.com", False), (3, "www.example.com", True)]
    assert (await call(site.org, rk.get_google_top, site.secret)).results == []  # read, but another client's phrase
    theirs = await call(site.other, rk.get_tracker)
    assert theirs.website is None and all(r.google is None for p in theirs.products for r in p.phrases)


async def test_google_events_are_kept_once_per_phrase_and_worded_for_the_website(site):
    async with fresh_worker_session() as db:
        await set_tenant(db, site.org)
        created = await rank_events.record_events(db, site.org)
        await db.commit()
    google = [(ev.kind, ev.rank, ev.rank_before) for _, ev in created if ev.surface == "google"]
    assert google == [("moved_up", 3, 12), ("entered_top10", 3, 12)]
    events = await call(site.org, rk.events)
    assert any(e.surface == "google" and e.headline.startswith("example.com moved up 9 places") for e in events)


async def test_only_website_clients_phrases_are_published_and_without_an_organisation(site, admin_conn):
    from app.tasks import client_keywords

    assert await client_keywords.publish_google_phrases([site.org, site.other]) == 1
    assert [r["phrase"] for r in await admin_conn.fetch("SELECT phrase FROM collector_google_phrases")] == [site.mat]  # the other set no site
    columns = {r["column_name"] for r in await admin_conn.fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'collector_google_phrases'")}
    assert columns == {"phrase", "rank", "updated_at"}
