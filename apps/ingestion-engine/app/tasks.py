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


@celery_app.task(name="app.tasks.run_ebay")
def run_ebay() -> dict:
    return asyncio.run(_run_ebay())


async def _run_ebay() -> dict:
    if not settings.ebay_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.ebay import EbayConnector

    try:
        connector = EbayConnector()
    except RuntimeError as exc:
        logger.info("ebay: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    signals, products, failed = await connector.fetch_signals()
    inserted_signals = await insert_raw_signals(signals)
    inserted_products = await insert_products(products)
    return {"inserted_signals": inserted_signals, "inserted_products": inserted_products, "failed_terms": failed}


@celery_app.task(name="app.tasks.run_etsy")
def run_etsy() -> dict:
    return asyncio.run(_run_etsy())


async def _run_etsy() -> dict:
    if not settings.etsy_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.etsy import EtsyConnector

    try:
        connector = EtsyConnector()
    except RuntimeError as exc:
        logger.info("etsy: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    signals, products, failed = await connector.fetch_signals()
    inserted_signals = await insert_raw_signals(signals)
    inserted_products = await insert_products(products)
    return {"inserted_signals": inserted_signals, "inserted_products": inserted_products, "failed_terms": failed}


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


@celery_app.task(name="app.tasks.run_dataforseo_keywords")
def run_dataforseo_keywords() -> dict:
    return asyncio.run(_run_dataforseo_keywords())


async def _run_dataforseo_keywords() -> dict:
    if not settings.dataforseo_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.dataforseo_keywords import DataForSeoKeywordsConnector

    try:
        connector = DataForSeoKeywordsConnector()
    except RuntimeError as exc:
        logger.info("dataforseo_keywords: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    # Real dollar cost, not a free quota — logged every run so spend
    # stays visible (config.py's own comment on dataforseo_daily_keyword_budget).
    logger.info("dataforseo_keywords: cost $%s this run", connector.last_cost_usd)
    return {"inserted": inserted, "failed": failed, "cost_usd": connector.last_cost_usd}


@celery_app.task(name="app.tasks.run_apify_social")
def run_apify_social() -> dict:
    return asyncio.run(_run_apify_social())


async def _run_apify_social() -> dict:
    if not settings.apify_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.apify_social import ApifySocialConnector

    try:
        connector = ApifySocialConnector()
    except RuntimeError as exc:
        logger.info("apify_social: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    summary: dict[str, dict] = {}
    total_cost = 0.0
    for source, result in (await connector.fetch_all()).items():
        summary[source] = {"inserted": await insert_raw_signals(result.signals), "failed": result.failed, "cost_usd": result.cost_usd}
        total_cost += result.cost_usd
        if result.failed:
            logger.warning("%s: %s", source, result.failed)
    # Real dollar cost (each run's settled usageTotalUsd) plus the account's
    # authoritative monthly total, logged every run so spend stays visible.
    logger.info("apify_social: cost $%.4f this run, $%s this billing month", total_cost, connector.monthly_usage_usd)
    summary["total_cost_usd"] = round(total_cost, 4)
    summary["monthly_usage_usd"] = connector.monthly_usage_usd
    return summary


@celery_app.task(name="app.tasks.run_slack")
def run_slack() -> dict:
    return asyncio.run(_run_slack())


async def _run_slack() -> dict:
    if not settings.slack_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.slack import SlackConnector

    try:
        connector = SlackConnector()
    except RuntimeError as exc:
        logger.info("slack: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    if failed:
        logger.warning("slack: %s", failed)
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
