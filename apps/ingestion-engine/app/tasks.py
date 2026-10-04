"""The producer tasks — each isolated the same way apps/api's own tasks
are: one source's failure (a dead credential, a target that 404s) never
takes down the others, and never crashes the Celery process.
"""

from __future__ import annotations

import asyncio
import logging

from app.celery_app import celery_app
from app.client_keywords import refresh_client_keywords
from app.config import settings
from app.db import insert_news_articles, insert_products, insert_raw_signals, is_enabled_in_admin
from app.job_runs import DISABLED_IN_ADMIN_REASON, track_run

logger = logging.getLogger(__name__)

# Returned when an admin has disabled the source (Admin -> Sources) — the
# producer-side kill switch, see app/db.py::enabled_in_admin.
_DISABLED_IN_ADMIN = {"skipped_disabled": True, "reason": DISABLED_IN_ADMIN_REASON}


@celery_app.task(name="app.tasks.run_google_trends")
def run_google_trends() -> dict:
    return asyncio.run(track_run("collect_google_trends", _run_google_trends()))


async def _run_google_trends() -> dict:
    if not settings.google_trends_connector_enabled:
        return {"skipped_disabled": True}
    if not await is_enabled_in_admin("google_trends"):
        return _DISABLED_IN_ADMIN
    from app.connectors.google_trends import GoogleTrendsConnector

    try:
        connector = GoogleTrendsConnector()
    except RuntimeError as exc:
        logger.info("google_trends: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    await refresh_client_keywords()
    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    return {
        "inserted": inserted, "failed_keywords": failed,
        "dataforseo_calls": connector.dataforseo_calls, "cost_usd": round(connector.cost_usd, 4),
    }


@celery_app.task(name="app.tasks.run_scrape")
def run_scrape() -> dict:
    return asyncio.run(track_run("collect_scrape", _run_scrape()))


async def _run_scrape() -> dict:
    if not settings.scrape_connector_enabled:
        return {"skipped_disabled": True}
    if not await is_enabled_in_admin("web_scraping"):
        return _DISABLED_IN_ADMIN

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


@celery_app.task(name="app.tasks.run_dataforseo_keywords")
def run_dataforseo_keywords() -> dict:
    return asyncio.run(track_run("collect_dataforseo_keywords", _run_dataforseo_keywords()))


async def _run_dataforseo_keywords() -> dict:
    if not settings.dataforseo_connector_enabled:
        return {"skipped_disabled": True}
    if not await is_enabled_in_admin("dataforseo_keywords"):
        return _DISABLED_IN_ADMIN
    from app.connectors.dataforseo_keywords import DataForSeoKeywordsConnector

    try:
        connector = DataForSeoKeywordsConnector()
    except RuntimeError as exc:
        logger.info("dataforseo_keywords: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    await refresh_client_keywords()
    items, failed = await connector.fetch_signals()
    inserted = await insert_raw_signals(items)
    # Real dollar cost, not a free quota — logged every run so spend
    # stays visible (config.py's own comment on dataforseo_daily_keyword_budget).
    logger.info("dataforseo_keywords: cost $%s this run", connector.last_cost_usd)
    return {"inserted": inserted, "failed": failed, "cost_usd": connector.last_cost_usd}


@celery_app.task(name="app.tasks.run_news")
def run_news() -> dict:
    return asyncio.run(track_run("collect_news", _run_news()))


async def _run_news() -> dict:
    # Not a trend source, so no Admin -> Sources toggle: NEWS_CONNECTOR_ENABLED is the switch.
    if not settings.news_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.news_rss import fetch_news

    articles, failed = await fetch_news(settings.news_feeds())
    return {"fetched": len(articles), "inserted": await insert_news_articles(articles), "failed_feeds": failed}


@celery_app.task(name="app.tasks.run_apify_social")
def run_apify_social() -> dict:
    return asyncio.run(track_run("collect_apify_social", _run_apify_social()))


async def _run_apify_social() -> dict:
    if not settings.apify_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.apify_social import ApifySocialConnector

    try:
        connector = ApifySocialConnector()
    except RuntimeError as exc:
        logger.info("apify_social: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    # Kill switch per platform: only platforms enabled in Admin -> Sources run.
    skipped = await connector.drop_disabled_platforms()
    summary: dict[str, dict] = {source: _DISABLED_IN_ADMIN for source in skipped}
    if not connector.platforms:
        return summary
    await refresh_client_keywords()
    total_cost = 0.0
    for source, result in (await connector.fetch_all()).items():
        summary[source] = {
            "fetched": len(result.signals),
            "inserted": await insert_raw_signals(result.signals),
            "stale_dropped": result.stale_dropped,
            "failed": result.failed,
            "cost_usd": result.cost_usd,
        }
        total_cost += result.cost_usd
        if result.failed:
            logger.warning("%s: %s", source, result.failed)
    # Real dollar cost (each run's settled usageTotalUsd) plus the account's
    # authoritative monthly total, logged every run so spend stays visible.
    logger.info("apify_social: cost $%.4f this run, $%s this billing month", total_cost, connector.monthly_usage_usd)
    summary["total_cost_usd"] = round(total_cost, 4)
    summary["monthly_usage_usd"] = connector.monthly_usage_usd
    return summary
