"""Ranking suggestions (app/seo_tips.py): each rule fires only on the data that supports it, backend search terms leave out the title's
words and other brands and fit Amazon's byte limit."""

from datetime import date

from app import rank_tracking as rt
from app import seo_tips as st
from app.google_ranks import GoogleRank, TopResult

DAY = date(2026, 12, 9)


def row(**over):
    base = dict(tracked_id=None, phrase="cork yoga mat", tag=None, status="ranked", rank=20, depth=50, organic=True, captured_on=DAY,
                monthly_searches=9000)
    return rt.TrackedRank(**{**base, **over})


def google(**over):
    base = dict(status="ranked", captured_on=DAY, rank=4, position=6, url="https://example.com/products/cork-mat", depth=30, features=[])
    return GoogleRank(**{**base, **over})


def kinds(tips):
    return [t.kind for t in tips]


def test_a_listing_missing_for_its_own_phrase_names_the_missing_words():
    (t,) = st.tips_for(row(status="not_found", rank=None), "Premium Cork Mat for Pilates")
    assert t.kind == "amazon_missing" and "“yoga” is missing from the title" in t.text
    assert st.tips_for(row(status="not_found", rank=None, tracked_id="t1"), "x") == []  # only for the product's own phrase
    (t,) = st.tips_for(row(status="not_found", rank=None), "Cork Yoga Mats")
    assert "active, in stock" in t.text  # every word is there (plural folded)


def test_ads_heavy_pages_and_paying_for_an_ad_on_top_of_a_top_place():
    assert kinds(st.tips_for(row(rank=30, sponsored_slots=8), "cork yoga mat")) == ["amazon_ads_heavy"]
    assert st.tips_for(row(rank=30, sponsored_slots=8, sponsored_rank=2), "cork yoga mat") == []  # already advertising
    assert kinds(st.tips_for(row(rank=2, sponsored_rank=1, sponsored_slots=3), "cork yoga mat")) == ["amazon_ad_overlap"]


def test_google_quick_wins_wrong_pages_and_competing_pages():
    assert kinds(st.tips_for(row(google=google(rank=14)), "cork yoga mat")) == ["google_quick_win"]
    assert "page 2 (#14)" in st.tips_for(row(google=google(rank=14)), "cork yoga mat")[0].text
    assert st.tips_for(row(google=google(rank=4)), "cork yoga mat") == []  # already on page 1, a product page
    assert kinds(st.tips_for(row(google=google(url="https://example.com/")), "cork yoga mat")) == ["google_wrong_page"]
    assert "your blog post" in st.tips_for(row(google=google(url="https://example.com/blogs/news/mats")), "cork yoga mat")[0].text
    two = google(own_urls=["https://example.com/products/a", "https://example.com/collections/mats"])
    assert kinds(st.tips_for(row(google=two), "cork yoga mat")) == ["google_competing"]


def test_a_phrase_won_by_articles_and_marketplaces_suggests_a_guide_or_getting_listed():
    top = [TopResult(domain="www.amazon.com", title="Cork mats"), TopResult(domain="www.reddit.com", title="Any good cork mat?"),
           TopResult(domain="www.nytimes.com", title="The 6 Best Yoga Mats of 2026"), TopResult(domain="www.ebay.com", title="cork mat"),
           TopResult(domain="www.verywellfit.com", title="Best Cork Yoga Mats, Tested"), TopResult(domain="www.walmart.com", title="Mats"),
           TopResult(domain="shop.liforme.com", title="Cork Mat")]
    (t,) = st.tips_for(row(google=google(rank=None, status="not_found", url=None, top=top)), "cork yoga mat")
    assert t.kind == "google_page_mix" and "2 articles, 3 marketplaces, 1 forum" in t.text and "liforme" not in t.text
    assert st.tips_for(row(google=google(rank=4, top=top)), "cork yoga mat") == []  # already on page 1


def test_only_the_ads_before_the_16th_organic_result_count_as_page_1():
    assert rt.page1_ads([1, 2, 3]) == 3
    assert rt.page1_ads([5, 17, 30, 80]) == 2  # 15 organic above the ad at 17; 27 above the one at 30
    assert rt.page1_ads([17]) == 0  # 16 organic results come first: the ad is on page 2


def test_tips_are_ordered_by_priority_then_searches():
    tips = st.ordered(st.tips_for(row(phrase="a", monthly_searches=10, google=google(rank=15)), None)
                      + st.tips_for(row(phrase="b", monthly_searches=900, google=google(rank=15)), None)
                      + st.tips_for(row(phrase="c", status="not_found", rank=None), "x"))
    assert [(t.phrase, t.kind) for t in tips] == [("c", "amazon_missing"), ("b", "google_quick_win"), ("a", "google_quick_win")]


def test_backend_search_terms_skip_title_words_and_brands_and_fit_the_limit():
    titles = ["Liforme Cork Mat", "Gaiam mat", "Yoga Mat, Thick, Eco Friendly, for Women with Strap and Bag", "Best Cork Mat"]
    terms, words = st.backend_terms("Cork Yoga Mat, Non Slip", [("liforme cork yoga mat", 50), ("thick yoga mats for women", 900),
                                    ("eco friendly mat", 300), ("best nike hoka mat", 5000)], ["cork mat with strap", "yoga mat bag"], titles)
    assert words == ["thick", "women", "eco", "friendly", "strap", "bag"]  # most searched first; "mats" folds to the title's "mat"
    # left out: "liforme"/"gaiam" start a title (brands), "nike"/"hoka" are in no title, "best" is a claim
    assert terms == "thick women eco friendly strap bag"
    words100 = " ".join(f"word{i}" for i in range(100))
    _, capped = st.backend_terms("", [(words100, 1)], [], ["x " + words100], limit=20)
    assert len(" ".join(capped).encode()) <= 20


# --- the endpoints (database) ------------------------------------------------------------------------------------------------------------

import json  # noqa: E402
import uuid  # noqa: E402

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from app.auth.dependencies import CurrentUser  # noqa: E402
from app.db import fresh_worker_session, set_tenant  # noqa: E402
from app.routers import rank_tracker as rk  # noqa: E402

TODAY = date.today()


@pytest.fixture
async def shop(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    phrase, secret = f"cork yoga mat {tag}", f"secret mat {tag}"
    org, other = await make_org(), await make_org()
    pid = await admin_conn.fetchval("INSERT INTO products (organization_id, name, sku, source, status, attributes) VALUES ($1, 'Cork Mat', 'B0MINE0001', "
                                    "'manual', 'active', $2::jsonb) RETURNING id", org, json.dumps({"search_query": [phrase]}))
    await admin_conn.execute("INSERT INTO tracked_keywords (organization_id, product_id, phrase) VALUES ($1, $2, $3)", org, pid, secret)  # tracked today
    for asin, place, title in (("B0RIVAL001", 1, "Liforme Thick Cork Yoga Mat for Women"), ("B0MINE0001", 30, f"Cork Yoga Mat {tag}")):
        await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, organic_rank, title) VALUES ($1, $2, $3, $4, $4, $5)",
                                 TODAY, phrase, asin, place, title)
    for asin, page in ((f"B0AD{i:06d}", i) for i in range(1, 8)):
        await admin_conn.execute("INSERT INTO amazon_sponsored_snapshots (captured_on, phrase, asin, page_rank) VALUES ($1, $2, $3, $4)", TODAY, phrase, asin, page)
    for ph, kw, vol in ((phrase, "thick liforme mat for women", 900), (secret, "secret thing", 5000)):
        await admin_conn.execute("INSERT INTO keyword_dynamics (captured_on, phrase, marketplace, keyword, search_volume) VALUES ($1, $2, 'amazon', $3, $4)",
                                 TODAY, ph, kw, vol)
    yield type("Shop", (), dict(org=org, other=other, pid=pid, phrase=phrase))
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)
    await admin_conn.execute("DELETE FROM amazon_sponsored_snapshots WHERE phrase = $1", phrase)
    await admin_conn.execute("DELETE FROM keyword_dynamics WHERE phrase = ANY($1)", [phrase, secret])
    await admin_conn.execute("DELETE FROM tracked_keywords WHERE product_id = $1", pid)


async def call(org, fn, *args):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db)


async def test_the_tracker_carries_the_tips_and_the_search_terms_use_only_readable_phrases(shop):
    (p,) = (await call(shop.org, rk.get_tracker)).products
    assert [t.kind for t in p.tips] == ["amazon_ads_heavy"]  # 7 ads, #30, no ad of its own
    terms = await call(shop.org, rk.get_search_terms, shop.pid)
    assert terms.words == ["thick", "women"]  # "liforme" is a rival's brand; the title has the rest
    assert "secret" not in terms.words  # the tracked phrase's keyword read is from the day it was tracked: not used
    with pytest.raises(HTTPException) as e:
        await call(shop.other, rk.get_search_terms, shop.pid)
    assert e.value.status_code == 404
