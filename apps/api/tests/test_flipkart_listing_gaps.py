"""Listing gaps on Flipkart (India, app/flipkart.py + GET /keywords/gaps): the client's Flipkart title (as a Flipkart search last showed it,
else its catalogue name) against the top Flipkart listings of each phrase. The US server reads no Flipkart."""

import uuid
from datetime import date, timedelta

from app.config import settings
from app.routers import keywords as kw
from tests.test_flipkart_rank import FSN, kurta_shop  # noqa: F401 (fixture)
from tests.test_keywords import call

TODAY = date.today()


async def test_the_india_gaps_compare_the_flipkart_title_with_the_top_flipkart_listings(kurta_shop, admin_conn):  # noqa: F811
    for place, title in ((1, "Cotton Kurta for Women Straight Printed"), (2, "Rayon Kurta Women Straight Printed"),
                         (3, "Women Straight Printed Kurta Cotton"), (5, "Printed Kurta Women Straight A-line")):
        await admin_conn.execute(
            "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency, url, source)"
            " VALUES ('flipkart', 'IN', $1, 'search', $2, $3, $4, $5, 499, 'INR', 'https://www.flipkart.com/x', 'scraper')",
            TODAY, kurta_shop.phrase, place, uuid.uuid4().hex[:16].upper(), title)
    await admin_conn.execute("UPDATE marketplace_listing_snapshots SET title = 'Cotton Kurta Blue' WHERE query = ANY($1) AND url LIKE $2",
                             [kurta_shop.phrase, kurta_shop.secret], f"%pid={FSN}%")
    out = await call(kurta_shop.org, kw.listing_gaps, kurta_shop.pid)
    f = out.flipkart
    assert (f.fsn, f.title, f.title_source) == (FSN, "Cotton Kurta Blue", "flipkart")
    (own,) = f.phrases
    assert (own.phrase, own.captured_on, own.top_listings) == (kurta_shop.phrase, TODAY, 6)  # mine and the other one count too
    terms = {g.term: g.in_top_listings for g in own.gaps}
    assert terms["straight"] == 4 and terms["printed"] == 4 and "cotton" not in terms  # already in my title
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE url LIKE $1", f"%pid={FSN}%")
    assert (await call(kurta_shop.org, kw.listing_gaps, kurta_shop.pid)).flipkart.title_source == "catalogue"


async def test_the_us_gaps_read_no_flipkart(kurta_shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "market", "US")
    assert (await call(kurta_shop.org, kw.listing_gaps, kurta_shop.pid)).flipkart is None
