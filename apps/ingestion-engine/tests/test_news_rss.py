"""News feeds: RSS and Atom parsing (shapes seen in the live feeds on 2026-10-04), one bad
feed not stopping the others, and the idempotent insert through the app_ingestion role."""

import asyncio
import os
import uuid
from datetime import datetime, timezone

import asyncpg
import httpx
import pytest

from app import db
from app.config import settings
from app.connectors import news_rss as mod

NOW = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>Feed</title>
  <item>
    <title><![CDATA[Ikea to shutter 3 small-format stores]]></title>
    <link>https://www.example.com/news/ikea/?utm_source=rss&amp;utm_medium=feed&amp;id=7#top</link>
    <description><![CDATA[<p>The retailer said <b>Friday</b> it will close them. The post Ikea closes appeared first on Example.</p>]]></description>
    <pubDate>Fri, 02 Oct 2026 12:04:00 -0400</pubDate>
  </item>
  <item><title>No link here</title><description>skipped</description></item>
  <item><title>Future dated</title><link>https://www.example.com/news/future</link><pubDate>Mon, 01 Jan 2029 00:00:00 +0000</pubDate></item>
  <item><title>Bad scheme</title><link>javascript:alert(1)</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
  <entry>
    <title>Atom headline</title>
    <link rel="self" href="https://www.example.com/feed/self"/>
    <link rel="alternate" href="https://www.example.com/blog/atom-headline"/>
    <published>2026-09-30T08:00:00Z</published>
    <summary>Short <i>summary</i>.</summary>
  </entry>
</feed>"""


def test_rss_item_becomes_a_clean_row():
    rows = mod.parse_feed(RSS, "Example", now=NOW)
    first = rows[0]
    assert first["source"] == "Example"
    assert first["title"] == "Ikea to shutter 3 small-format stores"
    assert first["url"] == "https://www.example.com/news/ikea/?id=7"  # utm_* and fragment gone, real parameter kept
    assert first["summary"] == "The retailer said Friday it will close them."  # HTML and WordPress boilerplate gone
    assert first["published_at"] == datetime(2026, 10, 2, 16, 4, tzinfo=timezone.utc)


def test_unusable_items_are_skipped_and_future_dates_clamped():
    rows = mod.parse_feed(RSS, "Example", now=NOW)
    assert [r["title"] for r in rows] == ["Ikea to shutter 3 small-format stores", "Future dated"]
    assert rows[1]["published_at"] == NOW


def test_atom_entry_uses_the_alternate_link():
    (row,) = mod.parse_feed(ATOM, "Blog", now=NOW)
    assert row["url"] == "https://www.example.com/blog/atom-headline"
    assert row["summary"] == "Short summary."
    assert row["published_at"] == datetime(2026, 9, 30, 8, 0, tzinfo=timezone.utc)


def test_long_excerpt_is_cut_and_garbage_is_not_fatal():
    long_feed = b"<rss><channel><item><title>T</title><link>https://e.com/a</link><description>" + b"word " * 200 + b"</description></item></channel></rss>"
    assert len(mod.parse_feed(long_feed, "E", now=NOW)[0]["summary"]) == mod.SNIPPET_CHARS
    assert mod.parse_feed(b"<html><body>not a feed", "E", now=NOW) == []
    assert mod.parse_feed(b"", "E", now=NOW) == []


def test_entities_are_not_expanded():
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "AAAAAAAAAA">]><rss><channel><item><title>&a;</title><link>https://e.com/x</link></item></channel></rss>'
    rows = mod.parse_feed(bomb, "E", now=NOW)
    assert not rows or "AAAAAAAAAA" not in rows[0]["title"]


def test_one_blocked_feed_does_not_stop_the_others(monkeypatch):
    monkeypatch.setattr(mod, "FEED_DELAY_SECONDS", 0)

    def handler(request: httpx.Request) -> httpx.Response:
        if "blocked" in request.url.host:
            return httpx.Response(403)
        if "page" in request.url.host:  # 200, but an HTML page, not a feed
            return httpx.Response(200, content=b"<html><body>Subscribe</body></html>")
        return httpx.Response(200, content=RSS)

    feeds = [
        {"name": "Blocked", "url": "https://blocked.example/feed"},
        {"name": "Page", "url": "https://page.example/feed"},
        {"name": "Open", "url": "https://open.example/feed"},
    ]
    rows, failed = asyncio.run(mod.fetch_news(feeds, transport=httpx.MockTransport(handler)))
    assert failed == ["Blocked", "Page"]
    assert {r["source"] for r in rows} == {"Open"} and len(rows) == 2


ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


@pytest.mark.skipif(not ADMIN_DSN, reason="TEST_ADMIN_DATABASE_URL not set — DB test skipped")
def test_insert_is_idempotent_through_the_ingestion_role():
    for url in (settings.database_url, ADMIN_DSN):
        assert url.rsplit("/", 1)[-1].split("?", 1)[0].endswith(("_ci", "_test")), "use a throwaway *_ci database"
    tag = uuid.uuid4().hex[:8]
    rows = [{"source": f"T{tag}", "title": f"h{i}", "url": f"https://e.com/{tag}/{i}", "summary": None, "published_at": NOW} for i in range(3)]

    async def cleanup():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await conn.execute("DELETE FROM news_articles WHERE source = $1", f"T{tag}")
        finally:
            await conn.close()

    try:
        assert asyncio.run(db.insert_news_articles(rows)) == 3
        assert asyncio.run(db.insert_news_articles(rows)) == 0
        assert asyncio.run(db.insert_news_articles(rows + [{**rows[0], "url": f"https://e.com/{tag}/new"}])) == 1
    finally:
        asyncio.run(cleanup())
