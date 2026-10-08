"""E-commerce news from publishers' own RSS/Atom feeds — for the clients' News page.

Not a Tier 2 scraper: a feed is the publisher's own invitation to read their
headlines. Per article this stores only what a feed is published for — headline,
a ~200-character excerpt (same scale as every other connector, DATA_ACQUISITION_TIERS.md
rules 2 and 5), link and date — and the page links out to the publisher.

Publishers that answer a feed request with 403/429 are blocking automated reads;
they are left out of the default list, not worked around. The defaults were all
checked live on 2026-10-04. These are not trend signals, so nothing here goes
through staged_raw_signals or the clustering pipeline.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from lxml import etree
from selectolax.parser import HTMLParser


logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; TrendIntelligenceBot/0.1; +https://example.com/bot)"

SNIPPET_CHARS = 200
MAX_PER_FEED = 25
FEED_DELAY_SECONDS = 1.0  # between feeds; they are different hosts, this is just polite
# Untrusted XML: no entity expansion, no network.
_PARSER = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, remove_comments=True)
_BOILERPLATE = re.compile(r"\s*The post .{0,300}? appeared first on .*$", re.S)  # WordPress feeds


def _plain(html: str | None) -> str:
    html = (html or "").strip()
    text = HTMLParser(html).text(separator=" ") if html else ""
    return " ".join(_BOILERPLATE.sub("", text).split())


def _snippet(text: str) -> str | None:
    if not text:
        return None
    return text if len(text) <= SNIPPET_CHARS else text[: SNIPPET_CHARS - 1].rstrip() + "…"


def _clean_url(url: str) -> str | None:
    """http(s) only, no fragment, no utm_* tracking parameters (so one article is one row)."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _date(text: str | None, now: datetime) -> datetime:
    """RFC 822 (RSS) or ISO 8601 (Atom). Missing, unparseable or in the future -> now."""
    if text:
        try:
            try:
                parsed = parsedate_to_datetime(text.strip())
            except (TypeError, ValueError):
                parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
            parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            return min(parsed.astimezone(timezone.utc), now)
        except (TypeError, ValueError, OverflowError):
            pass
    return now


def _child(item, *names: str) -> str | None:
    for name in names:
        el = item.find(f"{{*}}{name}")
        text = "".join(el.itertext()) if el is not None else ""  # itertext: Atom xhtml nests tags
        if text.strip():
            return text
    return None


def _link(item) -> str | None:
    for el in item.findall("{*}link"):  # RSS: <link>url</link>; Atom: <link href=… rel=alternate/>
        if el.get("rel", "alternate") == "alternate":
            return el.get("href") or el.text
    return None


def parse_feed(body: bytes, source: str, now: datetime | None = None) -> list[dict]:
    """Rows for news_articles: {source, title, url, summary, published_at}. Items
    without a title or an http(s) link are skipped."""
    now = now or datetime.now(timezone.utc)
    try:
        root = etree.fromstring(body, _PARSER)
    except etree.XMLSyntaxError:  # even recover=True raises on an empty body
        return []
    if root is None:
        return []
    rows = []
    for item in list(root.iter("{*}item", "{*}entry"))[:MAX_PER_FEED]:
        title = _plain(_child(item, "title"))
        url = _clean_url(_link(item) or "")
        if not title or not url:
            continue
        rows.append(
            {
                "source": source,
                "title": title,
                "url": url,
                "summary": _snippet(_plain(_child(item, "description", "summary", "content"))),
                "published_at": _date(_child(item, "pubDate", "published", "updated", "date"), now),
            }
        )
    return rows


async def fetch_news(feeds: list[dict], transport: httpx.AsyncBaseTransport | None = None) -> tuple[list[dict], list[str]]:
    """feeds: [{"name", "url"}]. Returns (rows, names of the feeds that failed). One feed
    failing never affects the others. `transport` is for tests."""
    rows: list[dict] = []
    failed: list[str] = []
    async with httpx.AsyncClient(
        timeout=15.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True, transport=transport
    ) as client:
        for i, feed in enumerate(feeds):
            if i:
                await asyncio.sleep(FEED_DELAY_SECONDS)
            try:
                response = await client.get(feed["url"])
                response.raise_for_status()
                parsed = parse_feed(response.content, feed["name"])
                if not parsed:  # a live feed always has items; a 200 with none is an HTML page or a dead feed
                    raise ValueError("no articles found in the response")
                rows.extend(parsed)
            except Exception as exc:  # noqa: BLE001 — isolated per feed
                logger.warning("news feed failed: %s (%s)", feed["name"], exc)
                failed.append(feed["name"])
    return rows, failed
