"""The producer tasks — each isolated the same way apps/api's own tasks
are: one source's failure (a dead credential, a target that 404s) never
takes down the others, and never crashes the Celery process.
"""

from __future__ import annotations

import asyncio
import logging

from app.celery_app import celery_app
from app.config import settings
from app.db import insert_products, insert_raw_signals

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.run_google_trends")
def run_google_trends() -> dict:
    return asyncio.run(_run_google_trends())


async def _run_google_trends() -> dict:
    if not settings.google_trends_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.google_trends import GoogleTrendsConnector

    try:
        connector = GoogleTrendsConnector()
    except RuntimeError as exc:
        logger.info("google_trends: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    return {"inserted": inserted, "failed_keywords": failed}


@celery_app.task(name="app.tasks.run_reddit")
def run_reddit() -> dict:
    return asyncio.run(_run_reddit())


async def _run_reddit() -> dict:
    if not settings.reddit_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.reddit import RedditConnector

    try:
        connector = RedditConnector()
    except RuntimeError as exc:
        logger.info("reddit: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    return {"inserted": inserted, "failed_subreddits": failed}


@celery_app.task(name="app.tasks.run_scrape")
def run_scrape() -> dict:
    return asyncio.run(_run_scrape())


async def _run_scrape() -> dict:
    if not settings.scrape_connector_enabled:
        return {"skipped_disabled": True}

    from app.scraping.run import run_target

    targets = settings.scrape_targets()
    all_signals: list[dict] = []
    all_products: list[dict] = []
    failed: list[str] = []

    for i, target in enumerate(targets):
        if i > 0:
            await asyncio.sleep(settings.scrape_request_delay_seconds)
        try:
            signals, products = await run_target(target)
            all_signals.extend(signals)
            all_products.extend(products)
        except Exception as exc:  # noqa: BLE001 — one target's failure isolated
            logger.warning("scrape target failed: %s (%s)", target.url, exc)
            failed.append(target.url)

    inserted_signals = await insert_raw_signals(all_signals)
    inserted_products = await insert_products(all_products)
    return {
        "inserted_signals": inserted_signals,
        "inserted_products": inserted_products,
        "failed_targets": failed,
    }


@celery_app.task(name="app.tasks.run_amazon")
def run_amazon() -> dict:
    return asyncio.run(_run_amazon())


async def _run_amazon() -> dict:
    if not settings.amazon_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.amazon import AmazonConnector

    try:
        connector = AmazonConnector()
    except RuntimeError as exc:
        logger.info("amazon: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    signals, products, failed = await connector.fetch_signals()
    inserted_signals = await insert_raw_signals(signals)
    inserted_products = await insert_products(products)
    return {"inserted_signals": inserted_signals, "inserted_products": inserted_products, "failed_terms": failed}


@celery_app.task(name="app.tasks.run_tiktok")
def run_tiktok() -> dict:
    return asyncio.run(_run_tiktok())


async def _run_tiktok() -> dict:
    if not settings.tiktok_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.tiktok import TikTokConnector

    try:
        connector = TikTokConnector()
    except RuntimeError as exc:
        logger.info("tiktok: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    return {"inserted": inserted, "failed": failed}


@celery_app.task(name="app.tasks.run_youtube")
def run_youtube() -> dict:
    return asyncio.run(_run_youtube())


async def _run_youtube() -> dict:
    if not settings.youtube_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.youtube import YouTubeConnector

    try:
        connector = YouTubeConnector()
    except RuntimeError as exc:
        logger.info("youtube: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    return {"inserted": inserted, "failed": failed}


@celery_app.task(name="app.tasks.run_keyword_planner")
def run_keyword_planner() -> dict:
    return asyncio.run(_run_keyword_planner())


async def _run_keyword_planner() -> dict:
    if not settings.keyword_planner_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.keyword_planner import KeywordPlannerConnector

    try:
        connector = KeywordPlannerConnector()
    except RuntimeError as exc:
        logger.info("keyword_planner: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    return {"inserted": inserted, "failed": failed}
