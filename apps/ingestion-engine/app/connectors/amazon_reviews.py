"""Recent Amazon reviews of the best-selling listing of a client phrase, for "what buyers say" on the Discover page (docs/SENTIMENT_PLAN.md).

Apify `axesso_data/amazon-reviews-scraper`, $0.0009 a review (probe of 2026-10-30 on amazon.in: 40 verified reviews, $0.036; the LLM label agreed
with the stars 32 times in 40). It replaced `junglee/amazon-reviews-scraper` ($0.005 a review, 17 in 20 in the 2026-10-08 probe): same reading, a fifth
of the price. It reads 10 reviews a page, takes the marketplace as a code ("com", "in") and needs no Amazon login.
The reviews are queued in `amazon_review_samples`; the API worker (apps/api app/tasks/sentiment.py) counts them with the LLM and deletes the text.

Probe findings that shape this module:
- Runs get a short timeout (`amazon_reviews_timeout_seconds`) and `maxItems` (junglee kept crawling for 8 minutes after delivering), and a run that
  times out is not a failure when it delivered reviews: they are already paid for and are kept. axesso's 40 came in 22 seconds.
- `sort: recent`, not the default "top reviews": the point is what buyers say now, and the most helpful reviews skew old.
- Only Amazon reviews are read. Comments on TikTok and YouTube were about the video, not the product (see app/sentiment.py in apps/api).
- Review text is NOT archived to S3 with the other raw vendor output: the project's rules 2 and 5 (docs/DATA_ACQUISITION_TIERS.md) allow a short snippet, not
  full third-party text. It waits in `amazon_review_samples` until counted and is then deleted.
"""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import httpx

from app.config import MARKET, settings
from app.connectors.apify_social import API_BASE, COST_SETTLE_SECONDS, POLL_WAIT_SECONDS, _read, _run_actor, check_monthly_budget

ACTOR = "axesso_data/amazon-reviews-scraper"
MAX_BODY = 1500  # characters of a review kept: the labelling call reads the first 400
PAGE = 10  # reviews on one page of the Actor


def review_input(asin: str, count: int) -> dict:
    return {"input": [{"asin": asin, "domainCode": MARKET.amazon_domain.removeprefix("www.amazon."), "sortBy": "recent",
                       "maxPages": math.ceil(count / PAGE), "reviewerType": "all_reviews", "formatType": "current_format", "mediaType": "all_contents"}]}


def _stars(value) -> int | None:
    """'5.0 out of 5 stars' (or a bare number) -> 5."""
    found = re.match(r"\s*(\d+(?:\.\d+)?)", str(value or ""))
    stars = round(float(found.group(1))) if found else None
    return stars if stars is not None and 1 <= stars <= 5 else None


def _day(value) -> date | None:
    """'Reviewed in India on 28 October 2026' or 'Reviewed in the United States on October 28, 2026' -> the date."""
    text = str(value or "").rsplit(" on ", 1)[-1].strip()
    for fmt in ("%d %B %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_reviews(items: list, phrase: str, asin: str) -> list[dict]:
    """Rows for amazon_review_samples. A review without an id, text or a 1 to 5 star rating is skipped (nothing to count), and so is a repeat."""
    rows: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        review_id = str(item.get("reviewId") or "").strip()
        body = " ".join(str(item.get("text") or "").split())[:MAX_BODY]
        stars = _stars(item.get("rating"))
        if not review_id or not body or stars is None or review_id in seen:
            continue
        seen.add(review_id)
        title = " ".join(str(item.get("title") or "").split())[:200]
        rows.append({"phrase": phrase, "asin": asin, "review_id": review_id, "rating": stars, "title": title or None, "body": body, "reviewed_on": _day(item.get("date"))})
    return rows


@dataclass
class ReviewResult:
    rows: list[dict] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    run_ids: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


async def fetch_reviews(targets: list[tuple[str, str]], today: date | None = None) -> ReviewResult:
    """Up to `amazon_reviews_per_phrase` recent reviews for each (phrase, ASIN). One run's failure never affects another's."""
    result = ReviewResult()
    count = settings.amazon_reviews_per_phrase
    headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
    async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
        await check_monthly_budget(client)  # raises ApifyBudgetReached at the monthly budget
        semaphore = asyncio.Semaphore(settings.apify_max_concurrent_runs)

        async def run(phrase: str, asin: str):
            async with semaphore:
                return await _run_actor(client, ACTOR, review_input(asin, count), count, settings.amazon_reviews_timeout_seconds)

        outcomes = await asyncio.gather(*(run(p, a) for p, a in targets), return_exceptions=True)
        for (phrase, asin), outcome in zip(targets, outcomes):
            if isinstance(outcome, BaseException):
                result.failed.append(f"{phrase}: {outcome}")
                continue
            result.run_ids.append(outcome.run_id)
            rows = parse_reviews(outcome.items, phrase, asin)
            if not rows:
                result.failed.append(f"{phrase}: no usable reviews for {asin}" + (f" ({outcome.problem})" if outcome.problem else ""))
                continue
            result.rows.extend(rows)  # a run that timed out after delivering reviews still counts: they are paid for
        if result.run_ids:
            await asyncio.sleep(COST_SETTLE_SECONDS)  # a run's cost is only final some seconds after it ends
        for run_id in result.run_ids:
            try:
                result.cost_usd += (await _read(client, f"{API_BASE}/actor-runs/{run_id}"))["data"].get("usageTotalUsd") or 0.0
            except Exception:  # noqa: BLE001 — cost reporting is best-effort, the reviews are what matter
                break
    return result
