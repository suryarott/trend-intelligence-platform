"""The product scraper's feed reader (app/connectors/scrape_feed.py) on feed days written to a temp folder, database inserts faked."""
import asyncio
import gzip
import hashlib
import json
from datetime import date
from decimal import Decimal

import pytest

from app import db, tasks
from app.config import settings
from app.connectors import scrape_feed as sf

DAY = "2026-11-02"


def rec(source, kind, etype, eid, query, title, **metrics):
    return {"schema_version": 2, "source": source, "kind": kind, "entity_type": etype, "entity_id": eid, "query": query,
            "url": f"https://x.test/{eid}", "title_or_snippet": title, "metrics": metrics,
            "published_at": "2026-10-30T12:00+00:00" if etype == "post" else None, "observed_at": f"{DAY}T04:31:00-05:00",
            "collector": f"product_scraper/{source}@abc", "run_id": "7", "watchlist_version": "w1"}


def write_day(root, source, rows, complete=True, corrupt=False, targets=None, rel=None):
    rel = rel or f"scrape/{source}/dt={DAY}"
    folder = root / rel
    folder.mkdir(parents=True)
    part = gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode(), mtime=0)
    (folder / "part-0000.jsonl.gz").write_bytes(part if not corrupt else part + b"x")
    manifest = {"schema_version": 2, "source": source, "day": DAY, "attempt": 3, "collector": f"product_scraper/{source}@abc",
                "parts": [{"key": f"{rel}/part-0000.jsonl.gz", "rows": len(rows),
                           "sha256": hashlib.sha256(part).hexdigest()}], "targets": targets or []}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    if complete:
        (folder / "_SUCCESS").write_text("")


SIGNAL = {"schema_version": 1, "day": DAY, "metric": "rank_climb", "value": 5, "unit": "places",
          "window": {"from": "2026-11-01", "to": DAY}, "source": "amazon_charts", "entity_type": "chart_entry", "entity_id": "B000000001",
          "query": "us:new-releases/kitchen", "title": "Pet bed, washable", "url": "https://www.amazon.com/dp/B000000001",
          "inputs": [{"day": "2026-11-01", "rank": 8}, {"day": DAY, "rank": 3}]}


@pytest.fixture
def feed(tmp_path, monkeypatch):
    write_day(tmp_path, "youtube_search", [
        rec("youtube_search", "social", "post", "vid00000001", "dog bed", "Dog bed review", views=1684),
        rec("youtube_search", "social", "search_term", "dog bed", "dog bed", "dog bed", post_count=2)])
    write_day(tmp_path, "amazon_charts", [
        rec("amazon_charts", "marketplace", "chart_entry", "B000000001", "us:new-releases/kitchen", "Pet bed, washable",
            rank=3, price=15.88, currency="USD", rating=4.1, review_count=44),
        rec("amazon_charts", "marketplace", "chart_entry", "B000000002", "us:new-releases/kitchen", "No price shown",
            rank=4, price=None, currency="USD")])
    write_day(tmp_path, "signals", [SIGNAL, {**SIGNAL, "metric": "price_change_pct", "value": -28.59, "unit": "%",
                                             "source": "generic_product", "entity_type": "product", "entity_id": "SKU1",
                                             "query": "lamps", "title": "Desk lamp", "inputs": [{"day": "2026-11-01", "price": 13.99},
                                                                                              {"day": DAY, "price": 9.99}]}])
    write_day(tmp_path, "pinterest_trends", [rec("pinterest_trends", "search", "search_term", "x", "pinterest:US", "x")], complete=False)
    long_path = "/pet/pdp/" + "very-long-product-slug-" * 8 + "w100.html"
    write_day(tmp_path, "search", [
        rec("search", "marketplace", "product", "walmart.com:5257371669", "us:dog bed", "Orthopedic dog bed",
            rank=1, price=23.99, currency="USD", rating=4.6, review_count=812, in_stock=True),
        rec("search", "marketplace", "product", f"wayfair.com:{long_path}", "us:dog bed", "Calming dog bed",
            rank=2, price=32.99, currency="USD", rating=None, review_count=None, in_stock=None),
        rec("search", "marketplace", "product", "ebay.com:/itm/1", "us:dog bed", "No price", rank=3, price=None, currency="USD")])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    staged, snaps = [], []

    async def fake_staged(rows):
        staged.extend(rows)
        return len(rows)

    async def fake_snaps(rows):
        snaps.extend(rows)
        return len(rows)

    monkeypatch.setattr(db, "insert_raw_signals", fake_staged)
    monkeypatch.setattr(db, "insert_marketplace_listings", fake_snaps)
    return tmp_path, staged, snaps


def test_a_complete_day_is_routed_by_kind(feed):
    _, staged, snaps = feed
    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert summary["days"] == {f"amazon_charts/{DAY}": "ok", f"amazon_products/{DAY}": "not_complete", f"youtube_search/{DAY}": "ok",
                               f"pinterest_trends/{DAY}": "not_complete", f"search/{DAY}": "ok", f"meta_ads/{DAY}": "not_complete",
                               f"site_bestsellers/{DAY}": "not_complete", f"social_profiles/{DAY}": "not_complete", f"signals/{DAY}": "ok",
                               f"stores/{DAY}": "not_complete"}  # in the default sources: no store day was written here
    by_id = {r["external_id"]: r for r in staged}
    post = by_id["post:vid00000001"]  # a post is one mention, whatever day it is seen
    assert post["source"] == "scrape_youtube_search" and post["raw_text"] == "Dog bed review"
    assert post["published_at"].isoformat() == "2026-10-30T12:00:00+00:00" and post["metrics"]["views"] == 1684
    assert post["collector_run_id"] == f"7@{DAY}#3" and post["query_set_version"] == "w1"
    assert by_id[f"search_term:dog bed:{DAY}"]["metrics"] == {"post_count": 2, "kind": "social", "entity_type": "search_term"}
    climb = by_id[f"signal:rank_climb:chart_entry:B000000001:us:new-releases/kitchen:{DAY}"]
    assert climb["source"] == "scrape_amazon_charts"
    assert climb["raw_text"] == "Pet bed, washable: up 5 places to #3 on Amazon new releases: kitchen"
    assert climb["metrics"]["inputs"][0] == {"day": "2026-11-01", "rank": 8}
    drop = by_id[f"signal:price_change_pct:product:SKU1:lamps:{DAY}"]
    assert drop["source"] == "scrape_generic_product" and drop["raw_text"] == "Desk lamp: price down 29% to 9.99"
    assert not any(r["source"] == "scrape_amazon_charts" and r["external_id"].startswith("chart_entry") for r in staged)
    assert len(snaps) == 3 and summary["skipped_rows"] == 2  # the rows without a price can't be snapshots
    s = snaps[0]
    assert (s["marketplace"], s["country"], s["page_type"], s["query"], s["rank"], s["product_id"], s["source"]) == \
        ("amazon", "US", "new_arrivals", "new-releases/kitchen", 3, "B000000001", "scraper")
    assert s["captured_on"] == date(2026, 11, 2) and s["rating_count"] == 44 and s["badges"] == []
    walmart, wayfair = snaps[1:]  # a keyword's results on each site: one search page per marketplace
    assert (walmart["marketplace"], walmart["country"], walmart["page_type"], walmart["query"], walmart["rank"]) == \
        ("walmart", "US", "search", "dog bed", 1)
    assert walmart["product_id"] == "5257371669" and walmart["in_stock"] is True and walmart["rating_count"] == 812
    def long_id(path):
        return sf.search_row(rec("search", "marketplace", "product", f"wayfair.com:{path}", "us:dog bed", "x", rank=2, price=1,
                                 currency="USD"))["product_id"]
    # a long id is cut with a stable hash: the same product every day, and two products that differ only at the end stay two
    long_path = wayfair["url"].removeprefix("https://x.test/wayfair.com:")
    assert len(wayfair["product_id"]) == 120 and wayfair["product_id"] == long_id(long_path)
    assert long_id(long_path.replace("w100", "w200")) != wayfair["product_id"]
    assert wayfair["mrp"] is None
    flipkart = sf.search_row(rec("search", "marketplace", "product", "flipkart.com:KTAG1", "in:kurta", "Cotton kurta", rank=1,
                                 price=499, list_price=999, currency="INR"))
    assert (flipkart["price"], flipkart["mrp"]) == (499, 999)
    assert flipkart["product_id"] == "KTAG1"  # a link without pid= keeps the scraper's id
    assert flipkart["brand"] is None  # no brand attribute sent
    flipkart_rec = rec("search", "marketplace", "product", "flipkart.com:KTAG1", "in:kurta", "Cotton kurta", rank=1, price=499, currency="INR")
    flipkart_rec["attributes"] = {"brand": "Libas"}
    assert sf.search_row(flipkart_rec)["brand"] == "Libas"


def test_flipkart_search_rows_are_keyed_by_fsn():
    r = rec("search", "marketplace", "product", "flipkart.com:/cotton-kurta/p/itm0a1b2c3d4e5f6", "in:kurta", "Cotton kurta", rank=3,
            price=499, currency="INR")
    r["url"] = "https://www.flipkart.com/cotton-kurta/p/itm0a1b2c3d4e5f6?pid=KTAGZ7YQH8XJ2MPA&lid=LSTKTAGZ7YQH8XJ2MPAABC&marketplace=FLIPKART"
    assert sf.search_row(r)["product_id"] == "KTAGZ7YQH8XJ2MPA"
    other = rec("search", "marketplace", "product", "ajio.com:/p/pid=KTAGZ7YQH8XJ2MPA", "in:kurta", "Kurta", rank=1, price=1, currency="INR")
    other["url"] = "https://www.ajio.com/p/x?pid=KTAGZ7YQH8XJ2MPA"
    assert sf.search_row(other)["product_id"] == "/p/pid=KTAGZ7YQH8XJ2MPA"  # only Flipkart links are read for an FSN
    assert sf.flipkart_fsn("https://www.flipkart.com/x/p/itm1?pid=short&lid=1") is None


def test_search_signals_read_as_one_site_and_keyword():
    base = {"source": "search", "query": "us:dog bed", "window": {"from": "2026-11-08", "to": DAY}}
    climb = {**base, "metric": "rank_climb", "value": 25, "unit": "places", "title": "Orthopedic dog bed",
             "entity_type": "product", "entity_id": "walmart.com:5257371669", "inputs": [{"rank": 30}, {"rank": 9}, {"rank": 5}]}
    assert sf.signal_text(climb) == 'Orthopedic dog bed: up 25 places to #5 on walmart.com search for "dog bed"'
    new = {**climb, "metric": "new_on_chart", "value": 3, "unit": "rank"}
    assert sf.signal_text(new) == 'Orthopedic dog bed: new at #3 on walmart.com search for "dog bed"'
    many = {**base, "metric": "top10_newcomers", "value": 4, "unit": "products", "title": "dog bed", "entity_type": "search_term",
            "entity_id": "walmart.com:dog bed", "inputs": [{"newcomers": 0}, {"newcomers": 4, "products": ["walmart.com:1"]}]}
    assert sf.signal_text(many) == '4 new products in the top 10 of walmart.com search for "dog bed"'
    assert sf.signal_text(SIGNAL) == "Pet bed, washable: up 5 places to #3 on Amazon new releases: kitchen"  # charts unchanged


def test_an_admin_off_switch_drops_that_sources_rows_and_snapshots(feed):
    _, staged, snaps = feed
    on = set(sf.STAGED_SOURCES) - {"scrape_amazon_charts", "scrape_search"}
    asyncio.run(sf.collect(date(2026, 11, 2), on))
    assert {r["source"] for r in staged} == {"scrape_youtube_search", "scrape_generic_product"} and snaps == []


def amazon_rec(asin, title, page_rank, organic_rank, sponsored_page_rank, site="amazon.in", **attrs):
    return {**rec("search", "marketplace", "product", f"{site}:{asin}", "in:face wash", title, rank=page_rank, price=281.0,
                  currency="INR", rating=4.1, review_count=3153, in_stock=None, page_rank=page_rank, organic_rank=organic_rank,
                  sponsored_page_rank=sponsored_page_rank, bought_past_month=70000),
            "schema_version": 5, "market": "in", "attributes": attrs}


def test_amazon_search_results_fill_the_tables_dataforseo_fills(tmp_path, monkeypatch):
    """Feed v5 Amazon results land in amazon_listing_snapshots (organic) and amazon_sponsored_snapshots (ads), keyed by the keyword,
    so run_amazon_snapshots finds a fresh snapshot and skips the phrase. Other sites and ad-only listings stay out of the listings."""
    write_day(tmp_path, "search", [
        amazon_rec("B000LQUA6M", "Simple Facial Wash", 1, None, 1),  # an ad only
        amazon_rec("B0GYCT961V", "Ghar Soaps De-Tan Face Wash", 2, 2, 2, best_seller=False, amazon_choice=True,
                   special_offers=["You pay ₹266.95 with coupon"], image_url="https://m.media-amazon.com/images/I/x.jpg"),
        amazon_rec("B096PJMGPL", "Minimalist Face Wash", 5, 3, None, best_seller=True, image_url="http://not-https.test/x.jpg"),
        amazon_rec("/itm/1", "Not an ASIN", 6, 4, None),
        {**amazon_rec("5257371669", "Walmart result", 1, 1, None), "entity_id": "walmart.com:5257371669"}])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "scrape_feed_sources", "search")
    monkeypatch.setattr(settings, "market", "IN")
    written = {"listings": [], "sponsored": [], "snaps": []}

    def fake(name):
        async def insert(rows):
            written[name].extend(rows)
            return len(rows)
        return insert
    monkeypatch.setattr(db, "insert_amazon_snapshots", fake("listings"))
    monkeypatch.setattr(db, "insert_amazon_sponsored", fake("sponsored"))
    monkeypatch.setattr(db, "insert_marketplace_listings", fake("snaps"))

    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert summary["amazon_listings"] == 2 and summary["amazon_sponsored"] == 2 and len(written["snaps"]) == 5
    ghar, minimalist = written["listings"]
    assert ghar == {"captured_on": date(2026, 11, 2), "phrase": "face wash", "asin": "B0GYCT961V", "rank": 2, "organic_rank": 2,
                    "title": "Ghar Soaps De-Tan Face Wash", "price": 281.0, "rating": 4.1, "reviews": 3153, "bought_past_month": 70000,
                    "best_seller": False, "amazon_choice": True, "special_offers": ["You pay ₹266.95 with coupon"],
                    "image_url": "https://m.media-amazon.com/images/I/x.jpg"}
    assert minimalist["best_seller"] and minimalist["image_url"] is None and minimalist["special_offers"] == []
    assert [(r["asin"], r["page_rank"], r["phrase"]) for r in written["sponsored"]] == [("B000LQUA6M", 1, "face wash"),
                                                                                     ("B0GYCT961V", 2, "face wash")]
    snaps = {r["product_id"]: r for r in written["snaps"]}  # the search rows keep the Amazon image and labels, never a "Sponsored" one
    assert (snaps["B0GYCT961V"]["image_url"], snaps["B0GYCT961V"]["badges"]) == ("https://m.media-amazon.com/images/I/x.jpg", ["Amazon's Choice"])
    assert (snaps["B096PJMGPL"]["image_url"], snaps["B096PJMGPL"]["badges"]) == (None, ["Best Seller"])
    assert snaps["B000LQUA6M"]["badges"] == []

    for rows in written.values():
        rows.clear()
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - {"scrape_search"}))  # an admin's off-switch stops them too
    assert written == {"listings": [], "sponsored": [], "snaps": []}


def test_a_search_record_from_before_v5_is_no_amazon_listing():
    old = rec("search", "marketplace", "product", "amazon.com:B0AAAAAAA1", "us:dog bed", "Dog bed", rank=1, price=20.0, currency="USD")
    assert sf.amazon_listing_row(old) is None and sf.amazon_sponsored_row(old) is None


def test_a_source_with_no_readable_day_in_the_whole_window_is_named(feed, monkeypatch):
    """`feed` has 2026-11-02 for most sources; pinterest_trends has it without _SUCCESS, meta_ads not at all."""
    monkeypatch.setattr(settings, "scrape_feed_sources", "youtube_search,pinterest_trends,meta_ads,signals")
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 3)
    everything = set(sf.STAGED_SOURCES)
    assert asyncio.run(sf.collect(date(2026, 11, 4), everything))["stale_sources"] == ["pinterest_trends", "meta_ads"]
    # switched off in Admin -> Sources: its silence is on purpose
    assert asyncio.run(sf.collect(date(2026, 11, 4), everything - {"scrape_meta_ads"}))["stale_sources"] == ["pinterest_trends"]
    assert asyncio.run(sf.collect(date(2026, 11, 5), everything))["stale_sources"] == ["youtube_search", "pinterest_trends", "meta_ads", "signals"]
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)  # today alone is normally unfinished: too short to tell
    assert asyncio.run(sf.collect(date(2026, 11, 5), everything))["stale_sources"] == []


def test_a_part_that_does_not_match_its_sha256_is_not_read(tmp_path, monkeypatch):
    write_day(tmp_path, "youtube_search", [rec("youtube_search", "social", "post", "v", "q", "t")], corrupt=True)
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    manifest, records, status = sf.read_day("youtube_search", DAY)
    assert records == [] and status.startswith("bad_part")


def test_each_server_reads_only_its_markets_rows(tmp_path, monkeypatch):
    write_day(tmp_path, "amazon_charts", [
        {**rec("amazon_charts", "marketplace", "chart_entry", "B0US", "us:new-releases/kitchen", "Kettle", rank=1, price=20.0,
               currency="USD"), "schema_version": 3, "market": "us"},
        {**rec("amazon_charts", "marketplace", "chart_entry", "B0IN", "in:new-releases/kitchen", "Tawa", rank=1, price=499.0,
               currency="INR"), "schema_version": 3, "market": "in"}])
    write_day(tmp_path, "youtube_search", [  # a pre-v3 row has no market: it is a US row
        rec("youtube_search", "social", "search_term", "dog bed", "dog bed", "dog bed", post_count=2)])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    staged, snaps = [], []

    async def fake_staged(rows):
        staged.extend(rows)
        return len(rows)

    async def fake_snaps(rows):
        snaps.extend(rows)
        return len(rows)
    monkeypatch.setattr(db, "insert_raw_signals", fake_staged)
    monkeypatch.setattr(db, "insert_marketplace_listings", fake_snaps)

    monkeypatch.setattr(settings, "market", "IN")
    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert [(s["product_id"], s["country"], s["currency"]) for s in snaps] == [("B0IN", "IN", "INR")]
    assert staged == [] and summary["other_market"] == 2
    snaps.clear()
    monkeypatch.setattr(settings, "market", "US")
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert [(s["product_id"], s["country"]) for s in snaps] == [("B0US", "US")] and len(staged) == 1


READ_AT = f"{DAY}T04:35:00-05:00"


def store_rec(pid, title, price, market="us"):
    return {**rec("stores", "marketplace", "product", f"shopify:{pid}", "acme.com", title, price=price, list_price=None, currency=None,
                  rating=None, review_count=None, in_stock=True),
            "schema_version": 4, "market": market, "url": f"https://acme.com/products/{pid}",
            "attributes": {"brand": "Acme", "product_type": "Tee", "tags": ["a"], "image_url": None, "availability": "in_stock"}}


def store_target(complete=True, blocked=False, failures=0, market="us", read_at=READ_AT):
    return {"target": "acme.com", "url": "https://acme.com/", "status": "ok", "run_id": "7", "rows": 2, "error": "", "store": {
        "market": market, "read_at": read_at, "stopped": None, "kind": "shopify", "robots_allows": True, "finished": True,
        "complete": complete, "unfinished": False, "product_count": 2, "consecutive_failures": failures, "blocked": blocked,
        "last_error": None, "credits": 3, "pages": 4, "blocks": 0, "refused": 0, "other_currency": 0, "network_errors": 0,
        "llm_pages": 0, "capped": False}}


@pytest.fixture
def store_db(monkeypatch):
    """The store tables, faked: one approved store whose last read saw its whole catalogue; product 1 seen before."""
    from datetime import datetime
    state = {"targets": {"acme.com": {"id": "t1", "domain": "acme.com", "kind": "unknown", "catalogue_complete": True,
                                      "blocked_at": None, "robots_checked_at": datetime.fromisoformat(f"{DAY}T00:00:00-05:00")}},
             "known": {"shopify:1"}, "snaps": [], "signals": [], "updates": []}

    async def store_targets():
        return state["targets"]

    async def known(domain):
        return set(state["known"])

    async def snaps(rows):
        new = [r for r in rows if r["product_key"] not in state["known"]]
        state["snaps"].extend(rows)
        state["known"] |= {r["product_key"] for r in rows}
        return len(new)

    async def signals(rows):
        state["signals"].extend(rows)
        return len(rows)

    async def update(target_id, **values):
        state["updates"].append(values)
        state["targets"]["acme.com"].update(values)

    for name, fn in (("store_targets", store_targets), ("known_store_products", known), ("insert_store_snapshots", snaps),
                     ("insert_raw_signals", signals), ("update_store_target", update)):
        monkeypatch.setattr(db, name, fn)
    monkeypatch.setattr(settings, "scrape_feed_sources", "stores")
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "market", "US")
    return state


def test_a_store_day_becomes_snapshots_new_at_signals_and_the_stores_row_once(tmp_path, monkeypatch, store_db):
    write_day(tmp_path, "stores", [store_rec(1, "Old tee", 20.0), store_rec(2, "New tee", 135.0)], targets=[store_target()])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    snap = {r["product_key"]: r for r in store_db["snaps"]}["shopify:2"]
    assert snap["price"] == Decimal("135.00") and snap["domain"] == "acme.com" and snap["brand"] == "Acme" and snap["tags"] == ["a"]
    assert snap["availability"] == "in_stock" and snap["captured_on"] == date(2026, 11, 2) and snap["collector_run_id"] == f"7@{DAY}#3"
    assert [(r["source"], r["external_id"], r["raw_text"]) for r in store_db["signals"]] ==         [("firecrawl_store", "acme.com:shopify:2", "New at acme.com: New tee, 135.00")]
    (values,) = store_db["updates"]
    assert values["kind"] == "shopify" and values["product_count"] == 2 and values["crawl_cursor"] is None and "blocked_at" not in values
    assert summary["stores"][DAY]["domains"]["acme.com"]["credits"] == 3 and summary["stores"][DAY]["credits_used"] == 3

    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))  # the same day again: nothing new, the row untouched
    assert len(store_db["signals"]) == 1 and len(store_db["updates"]) == 1


def test_no_new_at_from_a_sample_and_a_blocked_read_marks_the_store(tmp_path, monkeypatch, store_db):
    write_day(tmp_path, "stores", [store_rec(2, "New tee", 135.0)], targets=[store_target(complete=False, blocked=True, failures=3)])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert store_db["signals"] == []  # a capped or partly refused read is a sample: a product missing from it is not new
    (values,) = store_db["updates"]
    assert values["consecutive_failures"] == 3 and values["blocked_at"].isoformat() == "2026-11-02T04:35:00-05:00"


def test_stores_wait_while_the_switch_is_off_and_the_other_markets_store_is_left(tmp_path, monkeypatch, store_db):
    write_day(tmp_path, "stores", [store_rec(2, "Kurta", 499.0, market="in")], targets=[store_target(market="in")])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    assert asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES), stores_on=False))["days"] == {}
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert store_db["snaps"] == [] and store_db["updates"] == []


def test_new_at_waits_while_its_source_is_off_but_the_snapshots_still_land(tmp_path, monkeypatch, store_db):
    write_day(tmp_path, "stores", [store_rec(2, "New tee", 135.0)], targets=[store_target()])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - {"firecrawl_store"}))
    assert store_db["signals"] == [] and len(store_db["snaps"]) == 1


def test_the_task_does_nothing_while_off_or_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "scrape_feed_enabled", False)
    assert asyncio.run(tasks._run_scrape_feed()) == {"skipped_disabled": True}
    monkeypatch.setattr(settings, "scrape_feed_enabled", True)
    monkeypatch.setattr(settings, "scrape_feed_dir", "/tmp/feed")

    async def off(name):
        return False
    monkeypatch.setattr(tasks, "switch_is_on", off)
    assert asyncio.run(tasks._run_scrape_feed()) == {"skipped_disabled": True}


def test_the_reader_runs_every_3_hours_from_11_utc():
    """The scraper's adapters start 09:30 UTC and run one after another; a source that publishes after 11:00 is read the same day."""
    from app.celery_app import celery_app
    s = celery_app.conf.beat_schedule["run-scrape-feed"]
    assert s["task"] == "app.tasks.run_scrape_feed" and sorted(s["schedule"].hour) == [2, 5, 8, 11, 14, 17, 20, 23]
    assert sorted(s["schedule"].minute) == [0]


def product_rec(asin, market="in", **attrs):
    return {**rec("amazon_products", "marketplace", "product", asin, f"{market}:bestsellers/beauty", "Minimalist Face Wash",
                  price=284, list_price=299, currency="INR", rating=4.2, review_count=21904, in_stock=False,
                  bought_past_month=10000, bsr=12),
            "schema_version": 7, "market": market, "url": f"https://www.amazon.in/dp/{asin}",
            "attributes": {"brand": "Minimalist", "image_url": "https://m.media-amazon.com/images/I/x.jpg", "bsr_category": "Beauty",
                           "sub_ranks": ["#1 in Face Washes"], "seller": "Clicktech Retail", "first_available": "2 March 2021", **attrs}}


def test_best_seller_product_pages_fill_their_snapshot_table(tmp_path, monkeypatch):
    """Feed v7 `amazon_products` records land in bestseller_product_snapshots, this market's only; a bad id is skipped; the admin's
    scrape_amazon_products switch stops them."""
    write_day(tmp_path, "amazon_products", [product_rec("B08CHKQ4W1"), product_rec("B000000001", market="us"),
                                            product_rec("not-an-asin", image_url="http://x.test/a.jpg")])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "scrape_feed_sources", "amazon_products")
    monkeypatch.setattr(settings, "market", "IN")
    written = []

    async def insert(rows):
        written.extend(rows)
        return len(rows)
    monkeypatch.setattr(db, "insert_bestseller_products", insert)

    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert summary["bestseller_products"] == 1 and summary["skipped_rows"] == 1 and summary["other_market"] == 1
    [row] = written
    assert row == {"country": "IN", "captured_on": date(2026, 11, 2), "asin": "B08CHKQ4W1", "chart": "bestsellers/beauty",
                   "title": "Minimalist Face Wash", "brand": "Minimalist", "price": Decimal("284.00"), "mrp": Decimal("299.00"),
                   "currency": "INR", "rating": Decimal("4.2"), "rating_count": 21904, "in_stock": False, "bought_past_month": 10000,
                   "bsr": 12, "bsr_category": "Beauty", "sub_ranks": ["#1 in Face Washes"], "seller": "Clicktech Retail",
                   "first_available": "2 March 2021", "url": "https://www.amazon.in/dp/B08CHKQ4W1",
                   "image_url": "https://m.media-amazon.com/images/I/x.jpg"}
    written.clear()
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - {"scrape_amazon_products"}))
    assert written == []


def meta_rec(keyword, count, market="us"):
    return {**rec("meta_ads", "social", "search_term", keyword.lower(), f"{market}:{keyword}", keyword, ad_count=count),
            "schema_version": 6, "market": market}


def test_meta_ad_counts_fill_their_table_for_this_market_only(tmp_path, monkeypatch):
    """Feed v6 `meta_ads` records land in meta_ad_counts (phrase lower case); a missing or negative count is skipped; the admin's
    scrape_meta_ads switch stops them; nothing goes to staged signals."""
    write_day(tmp_path, "meta_ads", [meta_rec("Air Fryer", 87), meta_rec("Yoga Mat", 0), meta_rec("saree", 31, market="in"),
                                     meta_rec("bad", -1), meta_rec("none", None)])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "scrape_feed_sources", "meta_ads")
    monkeypatch.setattr(settings, "market", "US")
    written, staged = [], []

    async def insert(rows):
        written.extend(rows)
        return len(rows)

    async def stage(rows):
        staged.extend(rows)
        return len(rows)
    monkeypatch.setattr(db, "insert_meta_ad_counts", insert)
    monkeypatch.setattr(db, "insert_raw_signals", stage)

    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert summary["meta_ad_counts"] == 2 and summary["skipped_rows"] == 2 and summary["other_market"] == 1 and staged == []
    assert written == [{"captured_on": date(2026, 11, 2), "country": "US", "phrase": "air fryer", "ad_count": 87},
                       {"captured_on": date(2026, 11, 2), "country": "US", "phrase": "yoga mat", "ad_count": 0}]
    written.clear()
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - {"scrape_meta_ads"}))
    assert written == []


def test_meta_ads_is_read_by_default():
    from app.config import Settings
    assert "meta_ads" in Settings.model_fields["scrape_feed_sources"].default.split(",")


def test_an_ondemand_job_lands_in_the_search_tables_for_this_market_only(tmp_path, monkeypatch):
    """scrape/ondemand/job=<id>/ holds the daily search source's records for one phrase: same mappers, same tables, this market's rows."""
    rows = [{**amazon_rec("B0GYCT961V", "Ghar Soaps De-Tan Face Wash", 1, 1, None), "market": "in"},
            {**rec("search", "marketplace", "product", "flipkart.com:/p/x", "in:face wash", "Face wash 100 ml", rank=2, price=199.0,
                   currency="INR"), "market": "in"},
            {**rec("search", "marketplace", "product", "walmart.com:1", "us:face wash", "Face wash", rank=1, price=5.0,
                   currency="USD"), "market": "us"}]
    write_day(tmp_path, "search", rows, rel="scrape/ondemand/job=job-0001")
    write_day(tmp_path, "search", rows, complete=False, rel="scrape/ondemand/job=job-0002")
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "market", "IN")
    written = {"listings": [], "sponsored": [], "snaps": []}

    def fake(name):
        async def insert(rows):
            written[name].extend(rows)
            return len(rows)
        return insert
    monkeypatch.setattr(db, "insert_amazon_snapshots", fake("listings"))
    monkeypatch.setattr(db, "insert_amazon_sponsored", fake("sponsored"))
    monkeypatch.setattr(db, "insert_marketplace_listings", fake("snaps"))

    summary = asyncio.run(sf.load_ondemand("job-0001"))
    assert (summary["status"], summary["snapshots"], summary["amazon_listings"], summary["other_market"]) == ("ok", 2, 1, 1)
    assert sorted((r["marketplace"], r["query"], r["country"]) for r in written["snaps"]) == [
        ("amazon", "face wash", "IN"), ("flipkart", "face wash", "IN")]
    assert asyncio.run(sf.load_ondemand("job-0002")) == {"status": "not_complete"}
    with pytest.raises(ValueError, match="job id"):
        asyncio.run(sf.load_ondemand("../x"))


def test_the_ondemand_load_follows_the_search_feeds_switches(monkeypatch):
    monkeypatch.setattr(settings, "scrape_feed_enabled", False)
    assert asyncio.run(tasks._load_ondemand_job("job-0001"))["status"] == "switched_off"
    monkeypatch.setattr(settings, "scrape_feed_enabled", True)
    monkeypatch.setattr(settings, "scrape_feed_dir", "/tmp/feed")

    async def on(name):
        return True

    async def without_search(names):
        return set(names) - {"scrape_search"}
    monkeypatch.setattr(tasks, "switch_is_on", on)
    monkeypatch.setattr(tasks, "enabled_in_admin", without_search)
    assert asyncio.run(tasks._load_ondemand_job("job-0001"))["status"] == "switched_off"


def site_bestseller_rec(site, pid, rank, market="in", price=499.0, query="in:kitchen"):
    return {**rec("site_bestsellers", "marketplace", "product", f"{site}:{pid}", query, f"Product {pid}", rank=rank, price=price,
                  list_price=999.0, currency="INR", rating=4.3, review_count=1200, in_stock=True),
            "schema_version": 7, "market": market, "attributes": {}, "url": f"https://www.{site}{pid}?pid=ABCDEFGH12345678&lid=x"}


def test_site_best_seller_lists_land_as_bestseller_snapshots_keyed_by_department(tmp_path, monkeypatch):
    """`site_bestsellers` results become page_type bestseller rows, marketplace = the site's name, query = the department code; a
    Flipkart one is keyed by its FSN; a result without a price is skipped; the other market's rows and the admin's switch keep them out."""
    write_day(tmp_path, "site_bestsellers", [site_bestseller_rec("flipkart.com", "/p/itm1", 1),
                                             site_bestseller_rec("myntra.com", "/p/2", 2, price=None),
                                             site_bestseller_rec("target.com", "/p/3", 1, market="us", query="us:kitchen")])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "scrape_feed_sources", "site_bestsellers")
    monkeypatch.setattr(settings, "market", "IN")
    written = []

    async def insert(rows):
        written.extend(rows)
        return len(rows)

    async def none(rows):
        return 0
    monkeypatch.setattr(db, "insert_marketplace_listings", insert)
    for name in ("insert_raw_signals", "insert_amazon_snapshots", "insert_amazon_sponsored"):
        monkeypatch.setattr(db, name, none)

    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert summary["snapshots"] == 1 and summary["skipped_rows"] == 1 and summary["other_market"] == 1
    [row] = written
    assert (row["marketplace"], row["country"], row["page_type"], row["query"], row["product_id"], row["rank"], row["mrp"]) == (
        "flipkart", "IN", "bestseller", "kitchen", "ABCDEFGH12345678", 1, 999.0)
    written.clear()
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - {"scrape_site_bestsellers"}))
    assert written == []


def test_amazons_related_searches_from_the_feed_fill_the_table_dataforseo_fills(tmp_path, monkeypatch):
    """Feed v11 `related_searches` (Amazon's own, on a keyword's first record) land in amazon_related_searches the way DataForSEO's do:
    lower case, once each, never the phrase itself. India's stopped on 2026-11-22 because the scraper's daily read makes the paid read
    skip every phrase. Another site's record is ignored, and the admin's off-switch stops them too."""
    write_day(tmp_path, "search", [
        amazon_rec("B0GYCT961V", "Ghar Soaps De-Tan Face Wash", 2, 2, 2, related_searches=["Face Wash Men", "face wash", "Body  Wash"]),
        amazon_rec("B096PJMGPL", "Minimalist Face Wash", 5, 3, None),
        {**amazon_rec("5257371669", "Walmart result", 1, 1, None, related_searches=["walmart"]), "entity_id": "walmart.com:5257371669"}])
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "scrape_feed_sources", "search")
    monkeypatch.setattr(settings, "market", "IN")
    written = []

    async def insert(rows):
        written.extend(rows)
        return len(rows)

    async def nothing(rows):
        return 0
    monkeypatch.setattr(db, "insert_amazon_related", insert)
    for name in ("insert_amazon_snapshots", "insert_amazon_sponsored", "insert_marketplace_listings"):
        monkeypatch.setattr(db, name, nothing)

    summary = asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES)))
    assert summary["amazon_related"] == 2
    assert written == [{"captured_on": date(2026, 11, 2), "phrase": "face wash", "related": "face wash men", "position": 0},
                       {"captured_on": date(2026, 11, 2), "phrase": "face wash", "related": "body wash", "position": 1}]
    written.clear()
    asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - {"scrape_search"}))
    assert written == []


def read_one_source(monkeypatch, tmp_path, source, inserts, market="US", off=()):
    """collect() on one source's day with the named app.db inserts faked: (summary, {insert name: rows})."""
    monkeypatch.setattr(settings, "scrape_feed_dir", str(tmp_path))
    monkeypatch.setattr(settings, "scrape_feed_lookback_days", 1)
    monkeypatch.setattr(settings, "scrape_feed_sources", source)
    monkeypatch.setattr(settings, "market", market)
    written = {name: [] for name in inserts}

    def fake(name):
        async def insert(rows):
            written[name].extend(rows)
            return len(rows)
        return insert
    for name in inserts:
        monkeypatch.setattr(db, name, fake(name))
    return asyncio.run(sf.collect(date(2026, 11, 2), set(sf.STAGED_SOURCES) - set(off))), written


SEARCH_INSERTS = ("insert_raw_signals", "insert_marketplace_listings", "insert_amazon_snapshots", "insert_amazon_sponsored", "insert_amazon_related")


def test_aliexpress_and_alibaba_supplier_facts_are_kept_with_the_listing(tmp_path, monkeypatch):
    """Feed v9: every supplier fact the scraper read stays on the listing's row; empty ones are left out; another site has none."""
    alibaba = {**rec("search", "marketplace", "product", "alibaba.com:1600", "us:air fryer", "Air fryer 5L", rank=1, price=88.0, price_max=582.0,
                     currency="USD", min_order=2, supplier_years=7, supplier_level=4, reorder_rate_pct=31, response_hours=3, store_reviews=None,
                     organic_rank=1, sponsored_page_rank=2),
               "attributes": {"seller": "Ningbo Appliance Co.", "supplier_country": "CN", "order_unit": "pieces", "verified_supplier": True,
                              "tags": ["CE certified"], "delivery": None, "special_offers": []}}
    aliexpress = {**rec("search", "marketplace", "product", "aliexpress.us:3256", "us:air fryer", "Mini fryer", rank=1, price=30.0, currency="USD",
                        sold_count=5321, discount_pct=40), "attributes": {"choice": True, "free_shipping": False, "ship_from": "US"}}
    walmart = {**rec("search", "marketplace", "product", "walmart.com:1", "us:air fryer", "Fryer", rank=1, price=5.0, currency="USD"), "attributes": {}}
    write_day(tmp_path, "search", [alibaba, aliexpress, walmart])
    _, written = read_one_source(monkeypatch, tmp_path, "search", SEARCH_INSERTS)
    rows = {r["marketplace"]: r for r in written["insert_marketplace_listings"]}
    assert rows["alibaba"]["seller"] == "Ningbo Appliance Co."
    assert rows["alibaba"]["facts"] == {"price_max": 582.0, "min_order": 2, "supplier_years": 7, "supplier_level": 4, "reorder_rate_pct": 31,
                                        "response_hours": 3, "organic_rank": 1, "sponsored_page_rank": 2, "supplier_country": "CN",
                                        "order_unit": "pieces", "verified_supplier": True, "tags": ["CE certified"]}
    assert rows["aliexpress"]["facts"] == {"sold_count": 5321, "discount_pct": 40, "choice": True, "free_shipping": False, "ship_from": "US"}
    assert rows["walmart"]["facts"] is None and rows["walmart"]["seller"] is None


def meta_ad_rec(ad_id, keyword="Air Fryer", market="us", advertiser="Brand A"):
    return {**rec("meta_ads", "social", "ad", ad_id, f"{market}:{keyword}", "Buy now, 50% off", ad_variants=6), "schema_version": 8,
            "market": market, "published_at": "2026-10-20T07:00:00+00:00",
            "attributes": {"advertiser": advertiser, "advertiser_page_id": "p1", "landing_domain": "brand-a.com", "platforms": ["facebook", "instagram"]}}


def test_metas_top_ads_fill_their_table_without_the_ads_text(tmp_path, monkeypatch):
    write_day(tmp_path, "meta_ads", [meta_rec("Air Fryer", 87), meta_ad_rec("901"), meta_ad_rec("902", advertiser=None), meta_ad_rec("903", market="in")])
    names = ("insert_meta_ad_counts", "insert_meta_top_ads", "insert_raw_signals")
    summary, written = read_one_source(monkeypatch, tmp_path, "meta_ads", names)
    assert (summary["meta_ad_counts"], summary["meta_top_ads"], summary["skipped_rows"], summary["other_market"]) == (1, 1, 1, 1)
    assert written["insert_meta_top_ads"] == [{
        "captured_on": date(2026, 11, 2), "country": "US", "phrase": "air fryer", "ad_id": "901", "page_id": "p1", "page_name": "Brand A",
        "started_on": date(2026, 10, 20), "platforms": ["facebook", "instagram"], "ad_variants": 6, "landing_domain": "brand-a.com"}]
    _, written = read_one_source(monkeypatch, tmp_path, "meta_ads", names, off=["scrape_meta_ads"])
    assert not any(written.values())


def test_social_accounts_and_their_posts_fill_their_tables_on_both_servers(tmp_path, monkeypatch):
    """An account's page is the same everywhere and the scraper reads it once, for the first market it was added to: both servers keep it.
    Its posts are the brand's own, not mentions, so none is staged for trend clustering."""
    account = {**rec("social_profiles", "social", "account", "tiktok:@nike", "tiktok:@nike", "Nike (@nike): Just Do It", followers=9490297, following=12,
                     likes=70000000, post_count=1500), "schema_version": 10, "market": "us",
               "attributes": {"platform": "tiktok", "handle": "@nike", "verified": True, "account_category": "Sports", "bio_link": "https://nike.com"}}
    post = {**rec("social_profiles", "social", "post", "youtube:abc", "youtube:@nike", "New shoe", views=78000), "schema_version": 10, "market": "us",
            "attributes": {"platform": "youtube", "handle": "@nike"}}
    write_day(tmp_path, "social_profiles", [account, post])
    names = ("insert_social_accounts", "insert_social_posts", "insert_raw_signals")
    for market in ("US", "IN"):
        summary, written = read_one_source(monkeypatch, tmp_path, "social_profiles", names, market=market)
        assert (summary["social_accounts"], summary["social_posts"], summary["other_market"], written["insert_raw_signals"]) == (1, 1, 0, [])
        assert written["insert_social_accounts"] == [{
            "captured_on": date(2026, 11, 2), "account": "tiktok:@nike", "platform": "tiktok", "handle": "@nike", "title": "Nike (@nike): Just Do It",
            "url": "https://x.test/tiktok:@nike", "followers": 9490297, "following": 12, "likes": 70000000, "post_count": 1500, "verified": True,
            "category": "Sports", "bio_link": "https://nike.com", "image_url": None}]
        assert written["insert_social_posts"] == [{
            "captured_on": date(2026, 11, 2), "post_id": "youtube:abc", "account": "youtube:@nike", "title": "New shoe", "url": "https://x.test/youtube:abc",
            "views": 78000, "posted_on": date(2026, 10, 30)}]
    _, written = read_one_source(monkeypatch, tmp_path, "social_profiles", names, off=["scrape_social_profiles"])
    assert not any(written.values())


def test_social_profiles_is_read_by_default():
    from app.config import Settings
    assert "social_profiles" in Settings.model_fields["scrape_feed_sources"].default.split(",")
