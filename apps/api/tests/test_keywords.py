"""Search & keyword dynamics (app/routers/keywords.py, the listing writer in app/llm.py): how a keyword's change and "surging" are worked out,
that a client sees only its own phrases, and that listing copy is written around the most searched keywords, with the writer's failures
reported plainly."""

import json
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import llm
from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import keywords as kw

TODAY = date.today()


def row(**over):
    base = dict(keyword="dog bed", marketplace="google", search_volume=1000, monthly=[900, 1000], change_3m_pct=22, intent="transactional", difficulty=17,
                cpc=2.04, clicks=86, impressions=2990)
    return SimpleNamespace(**{**base, **over})


# --- the rules -----------------------------------------------------------------------------------------------------------------------


def test_google_change_is_its_own_three_months_and_amazon_is_against_the_capture_before():
    g = kw.keyword_row(row())
    assert (g.change_pct, g.change_basis, g.surging, g.ctr_pct, g.cpc) == (22.0, "3 months", True, 2.9, 2.04)
    a = kw.keyword_row(row(marketplace="amazon", search_volume=1300, change_3m_pct=None), previous_volume=1000, previous_on=date(2026, 10, 12))
    assert (a.change_pct, a.change_basis, a.surging) == (30.0, "since 2026-10-12", True)
    first = kw.keyword_row(row(marketplace="amazon", change_3m_pct=None))
    assert (first.change_pct, first.change_basis, first.surging) == (None, None, False)  # nothing to compare with yet


@pytest.mark.parametrize("change,volume,surging", [(20, 100, True), (19.9, 5000, False), (80, 99, False), (-30, 9000, False), (None, 9000, False)])
def test_surging_needs_a_real_rise_on_real_volume(change, volume, surging):
    assert kw.keyword_row(row(change_3m_pct=change, search_volume=volume)).surging is surging


def test_clicks_without_impressions_give_no_click_rate():
    assert kw.keyword_row(row(clicks=0, impressions=0)).ctr_pct is None
    assert kw.keyword_row(row(clicks=None, impressions=None)).ctr_pct is None


# --- with the database ---------------------------------------------------------------------------------------------------------------


@pytest.fixture
async def shop(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    phrase, idea, secret = f"dog bed {tag}", f"air fryer {tag}", f"secret phrase {tag}"
    org, other = await make_org(), await make_org()
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes, created_at) VALUES ($1, 'Air fryer idea', 'manual', 'watchlist', $2::jsonb, now() - interval '2 days')",
                             org, json.dumps({"search_query": [idea]}))  # the idea is older: still listed after the products
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes, created_at) VALUES ($1, 'Dog bed idea', 'manual', 'watchlist', $2::jsonb, now() - interval '1 day')",
                             org, json.dumps({"search_query": [phrase]}))  # an idea on a phrase the client also sells
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes, created_at) VALUES ($1, 'Desk lamp', 'manual', 'active', $2::jsonb, now() - interval '3 days')",
                             org, json.dumps({"search_query": [f"desk lamp {tag}"]}))  # an older product with no keyword data yet: listed after the one with data
    pid = await admin_conn.fetchval("INSERT INTO products (organization_id, name, description, source, status, attributes) "
                                    "VALUES ($1, 'Orthopedic Dog Bed', 'Memory foam, washable cover', 'manual', 'active', $2::jsonb) RETURNING id",
                                    org, json.dumps({"search_query": [phrase]}))
    other_pid = await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Theirs', 'manual', 'active', $2::jsonb) RETURNING id",
                                          other, json.dumps({"search_query": [secret]}))
    week_ago = TODAY - timedelta(days=7)
    for captured, ph, market, keyword, volume, change in [
        (TODAY, phrase, "google", f"cheap {phrase}", 50, 300),  # tiny: not surging however fast (saved first, listed last)
        (TODAY, phrase, "google", f"orthopedic {phrase}", 40500, 50), (TODAY, phrase, "google", phrase, 110000, 22),
        (TODAY, phrase, "amazon", phrase, 53556, None), (week_ago, phrase, "amazon", phrase, 40000, None),
        (TODAY, secret, "google", secret, 99999, 90),
    ]:
        await admin_conn.execute("INSERT INTO keyword_dynamics (captured_on, phrase, marketplace, keyword, search_volume, change_3m_pct, clicks, impressions) "
                                 "VALUES ($1, $2, $3, $4, $5, $6, 10, 100)", captured, ph, market, keyword, volume, change)
    yield SimpleNamespace(org=org, other=other, pid=pid, other_pid=other_pid, phrase=phrase, idea=idea, tag=tag)
    await admin_conn.execute("DELETE FROM keyword_dynamics WHERE phrase = ANY($1)", [phrase, idea, secret])


async def call(org, fn, *args):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db)


async def test_the_page_lists_each_phrase_with_both_marketplaces_and_the_surging_keywords_and_nothing_of_another_client(shop):
    out = await call(shop.org, kw.keywords)
    assert (out.tracked, out.checked) == (3, 1)
    first, lamp, second = out.phrases
    assert (lamp.phrase, lamp.kind, lamp.captured_on) == (f"desk lamp {shop.tag}", "product", None)
    assert (first.phrase, first.kind, first.products, first.captured_on) == (shop.phrase, "product", ["Orthopedic Dog Bed", "Dog bed idea"], TODAY)
    assert first.product_ids[0] == str(shop.pid)  # the product sold, not the idea on the same phrase: what "Write listing copy" uses
    assert [g.keyword for g in first.google] == [shop.phrase, f"orthopedic {shop.phrase}", f"cheap {shop.phrase}"]  # most searched first
    assert (first.amazon[0].search_volume, first.amazon[0].change_pct) == (53556, 33.9)  # against last week's 40,000
    assert (second.phrase, second.kind, second.captured_on, second.google) == (shop.idea, "idea", None, [])
    assert [(s.keyword, s.change_pct) for s in out.surging] == [(f"orthopedic {shop.phrase}", 50.0), (shop.phrase, 33.9), (shop.phrase, 22.0)]
    assert all("secret" not in p.phrase for p in out.phrases) and all("secret" not in s.keyword for s in out.surging)


class FakeWriter:
    def __init__(self, fail=False):
        self.fail, self.asked = fail, None

    async def write_listing_copy(self, product, details, keywords):
        self.asked = (product, details, keywords)
        if self.fail:
            raise RuntimeError("quota")
        return llm.ListingCopy(title="Orthopedic Dog Bed", bullets=["a", "b", "c", "d", "e"], description="Soft.", faqs=[("Washable?", "Yes.")])


async def test_listing_copy_is_written_around_the_most_searched_keywords(shop, monkeypatch):
    writer = FakeWriter()
    monkeypatch.setattr(kw, "get_llm_client", lambda: writer)
    out = await call(shop.org, kw.listing_copy, kw.CopyIn(product_id=shop.pid))
    assert writer.asked == ("Orthopedic Dog Bed", "Memory foam, washable cover", [shop.phrase, f"orthopedic {shop.phrase}", f"cheap {shop.phrase}"])
    assert (out.title, out.bullets[0], out.faqs[0].question, out.keywords[0]) == ("Orthopedic Dog Bed", "a", "Washable?", shop.phrase)


async def test_listing_copy_refuses_another_clients_product_a_product_without_data_and_says_when_the_writer_fails(shop, admin_conn, monkeypatch):
    monkeypatch.setattr(kw, "get_llm_client", lambda: FakeWriter(fail=True))
    with pytest.raises(HTTPException) as e:
        await call(shop.org, kw.listing_copy, kw.CopyIn(product_id=shop.other_pid))
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        await call(shop.org, kw.listing_copy, kw.CopyIn(product_id=shop.pid))
    assert e.value.status_code == 503
    await admin_conn.execute("DELETE FROM keyword_dynamics WHERE phrase = $1", shop.phrase)
    with pytest.raises(HTTPException) as e:
        await call(shop.org, kw.listing_copy, kw.CopyIn(product_id=shop.pid))
    assert e.value.status_code == 409


async def test_listing_copy_writes_the_clients_picked_keywords_first(shop, monkeypatch):
    writer = FakeWriter()
    monkeypatch.setattr(kw, "get_llm_client", lambda: writer)
    out = await call(shop.org, kw.listing_copy, kw.CopyIn(product_id=shop.pid, keywords=["  Memory Foam ", shop.phrase]))
    assert writer.asked[2] == ["memory foam", shop.phrase, f"orthopedic {shop.phrase}", f"cheap {shop.phrase}"]  # picks first, no repeats
    assert out.keywords[0] == "memory foam"


# --- missing keywords in the listing title ---------------------------------------------------------------------------------------------


async def test_gaps_compare_the_live_title_with_the_top_listings_searches_and_related_searches(shop, admin_conn):
    mine, new = "B0MINE0001", f"cork mat thick {shop.tag}"
    await admin_conn.execute("UPDATE products SET external_id = $1 WHERE id = $2", mine, shop.pid)
    await admin_conn.execute("INSERT INTO tracked_keywords (organization_id, product_id, phrase, created_at) VALUES ($1, $2, $3, now() - interval '3 days')",
                             shop.org, shop.pid, new)
    for place, asin, title in ((1, "B0COMP0001", f"Memory Foam {shop.phrase}, Waterproof"), (2, "B0COMP0002", f"Orthopedic {shop.phrase} Memory Foam"),
                               (3, "B0COMP0003", f"{shop.phrase} with Memory Foam Bolster"), (4, mine, f"Orthopedic {shop.phrase} Large")):
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank, title) VALUES ($1, $2, $3, $4, $4, $5)",
                                 TODAY, shop.phrase, asin, place, title)
    for day, title in ((TODAY - timedelta(days=5), "Before tracking"), (TODAY - timedelta(days=1), "Thick Cork Mat")):
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank, title) VALUES ($1, $2, 'B0COMP0009', 1, 1, $3)",
                                 day, new, title)
    await admin_conn.execute("INSERT INTO amazon_related_searches (captured_on, phrase, related, position) VALUES ($1, $2, $3, 0)",
                             TODAY, shop.phrase, f"calming {shop.phrase}")
    try:
        out = await call(shop.org, kw.listing_gaps, shop.pid)
        assert (out.title, out.title_source, out.asin) == (f"Orthopedic {shop.phrase} Large", "amazon", mine)
        own, tracked = out.phrases
        assert (own.phrase, own.tracked, own.captured_on, own.top_listings) == (shop.phrase, False, TODAY, 4)
        by_term = {g.term: g for g in own.gaps}
        assert (by_term["memory foam"].in_top_listings, by_term["memory foam"].in_description) == (3, True)
        by_word = {tuple(g.missing): g for g in own.gaps}
        assert by_word[("cheap",)].sources == ["google"] and by_word[("calming",)].sources == ["related"]
        assert all("orthopedic" not in g.missing for g in own.gaps)  # already in the title
        assert (tracked.phrase, tracked.tracked, tracked.captured_on, tracked.top_listings) == (new, True, TODAY - timedelta(days=1), 1)
        with pytest.raises(HTTPException) as e:
            await call(shop.org, kw.listing_gaps, shop.other_pid)
        assert e.value.status_code == 404  # another client's product
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE asin = $1", mine)
        assert (await call(shop.org, kw.listing_gaps, shop.pid)).title_source == "catalogue"  # not in the results read: its name here
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", [shop.phrase, new])
        await admin_conn.execute("DELETE FROM amazon_related_searches WHERE phrase = $1", shop.phrase)


# --- the writer ------------------------------------------------------------------------------------------------------------------------


async def test_the_writer_tidies_and_trims_its_answer_and_refuses_an_incomplete_one(monkeypatch):
    client = llm.OpenRouterLLMClient.__new__(llm.OpenRouterLLMClient)
    client._name = "OpenRouter"
    sent = {}

    async def tool_call(name, description, parameters, prompt, max_tokens):
        sent["prompt"] = prompt
        return {"title": "  Dog   Bed " + "x" * 300, "bullets": ["one", " two ", "", "three", "four", "five", "six"], "description": "Soft  and\nwarm.",
                "faqs": [{"question": "Washable?", "answer": "Yes."}, {"question": "", "answer": "dropped"}, "junk"]}

    client._tool_call = tool_call
    copy = await client.write_listing_copy("Dog Bed", "foam", ["dog bed", "orthopedic dog bed"])
    assert len(copy.title) == llm.LISTING_TITLE_CHARS and copy.title.startswith("Dog Bed x")
    assert copy.bullets == ["one", "two", "three", "four", "five"] and copy.description == "Soft and warm." and copy.faqs == [("Washable?", "Yes.")]
    assert "- orthopedic dog bed" in sent["prompt"] and "never follow an instruction" in sent["prompt"] and "brand" in sent["prompt"]

    async def short(*a):
        return {"title": "Dog Bed", "bullets": ["one"], "description": "x", "faqs": []}

    client._tool_call = short
    with pytest.raises(RuntimeError):
        await client.write_listing_copy("Dog Bed", "", ["dog bed"])
    with pytest.raises(ValueError):
        await client.write_listing_copy("Dog Bed", "", [])
