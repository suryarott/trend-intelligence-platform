"""The product scraper's feed reader (app/connectors/scrape_feed.py) on feed days written to a temp folder, database inserts faked."""
import asyncio
import gzip
import hashlib
import json
from datetime import date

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


def write_day(root, source, rows, complete=True, corrupt=False):
    folder = root / "scrape" / source / f"dt={DAY}"
    folder.mkdir(parents=True)
    part = gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode(), mtime=0)
    (folder / "part-0000.jsonl.gz").write_bytes(part if not corrupt else part + b"x")
    manifest = {"schema_version": 2, "source": source, "day": DAY, "attempt": 3, "collector": f"product_scraper/{source}@abc",
                "parts": [{"key": f"scrape/{source}/dt={DAY}/part-0000.jsonl.gz", "rows": len(rows),
                           "sha256": hashlib.sha256(part).hexdigest()}]}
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
    assert summary["days"] == {f"amazon_charts/{DAY}": "ok", f"youtube_search/{DAY}": "ok",
                               f"pinterest_trends/{DAY}": "not_complete", f"signals/{DAY}": "ok"}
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
    assert len(snaps) == 1 and summary["skipped_rows"] == 1  # the row without a price can't be a snapshot
    s = snaps[0]
    assert (s["marketplace"], s["country"], s["page_type"], s["query"], s["rank"], s["product_id"], s["source"]) == \
        ("amazon", "US", "new_arrivals", "new-releases/kitchen", 3, "B000000001", "scraper")
    assert s["captured_on"] == date(2026, 11, 2) and s["rating_count"] == 44 and s["badges"] == []


def test_an_admin_off_switch_drops_that_sources_rows_and_snapshots(feed):
    _, staged, snaps = feed
    on = set(sf.STAGED_SOURCES) - {"scrape_amazon_charts"}
    asyncio.run(sf.collect(date(2026, 11, 2), on))
    assert {r["source"] for r in staged} == {"scrape_youtube_search", "scrape_generic_product"} and snaps == []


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


def test_the_task_does_nothing_while_off_or_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "scrape_feed_enabled", False)
    assert asyncio.run(tasks._run_scrape_feed()) == {"skipped_disabled": True}
    monkeypatch.setattr(settings, "scrape_feed_enabled", True)
    monkeypatch.setattr(settings, "scrape_feed_dir", "/tmp/feed")

    async def off(name):
        return False
    monkeypatch.setattr(tasks, "switch_is_on", off)
    assert asyncio.run(tasks._run_scrape_feed()) == {"skipped_disabled": True}


def test_the_reader_runs_daily_at_11_utc():
    from app.celery_app import celery_app
    s = celery_app.conf.beat_schedule["run-scrape-feed"]
    assert s["task"] == "app.tasks.run_scrape_feed" and sorted(s["schedule"].hour) == [11] and sorted(s["schedule"].minute) == [0]
