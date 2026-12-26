"""The producer tasks — each isolated the same way apps/api's own tasks
are: one source's failure (a dead credential, a target that 404s) never
takes down the others, and never crashes the Celery process.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.celery_app import celery_app
from app.client_keywords import refresh_client_keywords, refresh_market_keywords
from app.query_sets import active_keywords, client_keywords
from app.config import settings
from app.db import (
    amazon_review_candidates,
    amazon_snapshot_dates,
    bestseller_snapshot_dates,
    chosen_industries,
    due_creators,
    mark_creators_tracked,
    client_seed_keywords,
    hashtags_counted_today,
    hashtag_sizes,
    insert_amazon_snapshots,
    insert_amazon_related,
    insert_amazon_sponsored,
    rank_phrases,
    google_phrases,
    google_serp_dates,
    insert_google_serps,
    insert_bestseller_snapshots,
    insert_news_articles,
    insert_raw_signals,
    insert_review_samples,
    insert_social_counters,
    insert_trending_hashtags,
    enabled_in_admin,
    is_enabled_in_admin,
    keyword_volume_signals_known,
    keywords_sampled_recently,
    latest_counter_dates,
    insert_meta_ad_searches,
    insert_meta_ads,
    meta_ad_search_dates,
    phrases_without_meta_ads,
    switch_is_on,
)
from app.quota import try_reserve
from app.job_runs import DISABLED_IN_ADMIN_REASON, SWITCHED_OFF_IN_ADMIN_REASON, track_run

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
    keywords = active_keywords()
    known = await keyword_volume_signals_known(keywords)  # one signal per phrase, ever: asking again is paid and inserts nothing
    fresh = [k for k in keywords if k not in known]
    if not fresh:
        return {"inserted": 0, "already_known": len(known), "cost_usd": 0.0}
    items, failed = await connector.fetch_signals(keywords=fresh)
    inserted = await insert_raw_signals(items)
    # Real dollar cost, not a free quota — logged every run so spend
    # stays visible (config.py's own comment on dataforseo_daily_keyword_budget).
    logger.info("dataforseo_keywords: cost $%s this run", connector.last_cost_usd)
    return {"inserted": inserted, "failed": failed, "already_known": len(known), "cost_usd": connector.last_cost_usd}


def _clean_keywords(keywords) -> list[str]:
    """Lower-cased, de-duplicated, sane-length search phrases (at most 60): this is input from another service."""
    seen: list[str] = []
    for k in keywords or []:
        if k is None:
            continue
        k = " ".join(str(k).lower().split())
        if 2 <= len(k) <= 100 and k not in seen:
            seen.append(k)
    return seen[:60]


@celery_app.task(name="app.tasks.collect_for_keywords")
def collect_for_keywords(keywords: list[str], max_cost_usd: float = 0.5) -> dict:
    """Called by apps/api when a client uploads products (app/tasks/onboarding.py): collect Google Trends signals and
    DataForSEO keyword volumes for just those products' search phrases, now instead of at the next scheduled run."""
    return asyncio.run(track_run("collect_for_client_keywords", _collect_for_keywords(_clean_keywords(keywords), float(max_cost_usd))))


async def _collect_for_keywords(keywords: list[str], max_cost_usd: float) -> dict:
    out: dict = {"keywords": len(keywords), "cost_usd": 0.0}
    if not keywords:
        return {**out, "note": "no keywords"}

    # Google Trends (DataForSEO route)
    if not settings.google_trends_connector_enabled or not await is_enabled_in_admin("google_trends"):
        out["google_trends"] = {"skipped": "Google Trends is switched off"}
    else:
        from app.connectors.google_trends import GoogleTrendsConnector

        try:
            connector = GoogleTrendsConnector()
            items, failed = await connector.fetch_for(keywords, max_cost_usd)
            out["google_trends"] = {"inserted": await insert_raw_signals(items), "not_fetched": failed, "cost_usd": round(connector.cost_usd, 4)}
            out["cost_usd"] += connector.cost_usd
        except Exception as exc:  # noqa: BLE001 — one source's failure never stops the others
            out["google_trends"] = {"failed": f"{type(exc).__name__}: {exc}"}

    # DataForSEO keyword volumes
    if not settings.dataforseo_connector_enabled or not await is_enabled_in_admin("dataforseo_keywords"):
        out["dataforseo_keywords"] = {"skipped": "DataForSEO keywords is switched off"}
    elif out["cost_usd"] >= max_cost_usd:
        out["dataforseo_keywords"] = {"skipped": "this pull's budget is used up"}
    else:
        from app.connectors.dataforseo_keywords import DataForSeoKeywordsConnector

        try:
            known = await keyword_volume_signals_known(keywords)  # one signal per phrase, ever: asking again is paid and inserts nothing
            fresh = [k for k in keywords if k not in known]
            if not fresh:
                out["dataforseo_keywords"] = {"inserted": 0, "already_known": len(known), "cost_usd": 0.0}
            else:
                connector = DataForSeoKeywordsConnector()
                items, failed = await connector.fetch_signals(keywords=fresh)
                out["dataforseo_keywords"] = {"inserted": await insert_raw_signals(items), "failed": failed, "already_known": len(known), "cost_usd": connector.last_cost_usd}
                out["cost_usd"] += float(connector.last_cost_usd or 0)
        except Exception as exc:  # noqa: BLE001
            out["dataforseo_keywords"] = {"failed": f"{type(exc).__name__}: {exc}"}
    out["cost_usd"] = round(out["cost_usd"], 4)
    return out


@celery_app.task(name="app.tasks.collect_social_for_keywords")
def collect_social_for_keywords(
    keywords: list[str], video_keywords: list[str] | None = None, max_cost_usd: float = 2.0, videos_per_phrase: int = 8,
) -> dict:
    """Called by apps/api when a client uploads products: the Instagram and TikTok hashtag counters for every phrase,
    and a sample of the last week's TikTok and YouTube videos (views, likes, shares), `videos_per_phrase` of each, for the
    phrases in video_keywords: the data a virality score reads. Stops at max_cost_usd and at the Apify monthly budget."""
    per_phrase = max(3, min(int(videos_per_phrase), 30))
    return asyncio.run(
        track_run(
            "collect_social_for_client_keywords",
            _collect_social_for_keywords(_clean_keywords(keywords), _clean_keywords(video_keywords), float(max_cost_usd), per_phrase),
        )
    )


async def _collect_social_for_keywords(keywords: list[str], video_keywords: list[str], max_cost_usd: float, videos_per_phrase: int = 8) -> dict:
    from app.connectors.apify_social import ApifyBudgetReached

    out: dict = {"keywords": len(keywords), "cost_usd": 0.0}
    if not settings.apify_api_token:
        return {**out, "note": "Apify is not configured"}

    # Counters and videos are independent and each takes minutes (a TikTok hashtag count is about 30 s, a TikTok video search 20 s to 3
    # minutes), so they run together: one after the other took 15+ minutes for 15 phrases. The videos get what the counters will
    # not need (about a cent a phrase, counted up front) so the two together stay inside max_cost_usd.
    counters_reserve = len(keywords) * 0.012

    async def counters_part() -> None:
        # Counters: total posts (and views) per hashtag, today's snapshot. A long phrase is counted under its own tag and its broadest
        # ("foldable aluminum laptop stand" -> and #laptopstand) and the bigger of the two is the one kept from then on: TikTok answers for
        # any string, so a made-up tag has an answer too, just a tiny one. A second upload the same day (or "Analyse again") does not pay for
        # the hashtags already counted.
        if not settings.social_counters_enabled:
            out["counters"] = {"skipped": "hashtag counters are switched off"}
            return
        if not keywords:
            return
        from app.connectors.apify_counters import collect, count_candidates

        try:
            wanted = list(dict.fromkeys(t for k in keywords for t in count_candidates(k)))
            counted = await hashtags_counted_today(wanted)
            todo = [h for h in wanted if h not in counted]
            counters: dict = {"hashtags": len(todo), "inserted": 0, "failed": [], "cost_usd": 0.0, "already_fresh": len(counted)}
            if todo:
                result = await collect(todo, include_trending=False)
                counters["inserted"] += await insert_social_counters(result.counters)
                counters["failed"] += result.failed
                counters["cost_usd"] += result.cost_usd
            counters["cost_usd"] = round(counters["cost_usd"], 4)
            out["counters"] = counters
            out["cost_usd"] += counters["cost_usd"]
        except ApifyBudgetReached as exc:
            out["counters"] = {"skipped": str(exc)}
        except Exception as exc:  # noqa: BLE001
            out["counters"] = {"failed": f"{type(exc).__name__}: {exc}"}

    async def videos_part() -> None:
        # Recent videos, for the phrases chosen: what a virality score reads
        budget = max_cost_usd - counters_reserve
        if not video_keywords:
            out["videos"] = {"skipped": "no phrases chosen for video samples"}
        elif not settings.apify_connector_enabled:
            out["videos"] = {"skipped": "the Apify social collector is switched off"}
        elif budget <= 0:
            out["videos"] = {"skipped": "this pull's budget is used up"}
        else:
            from app.connectors.apify_social import ApifySocialConnector

            sampled = await keywords_sampled_recently(video_keywords)  # pulled in the last 3 days: not paid for twice
            fresh_videos = [k for k in video_keywords if k not in sampled]
            try:
                if not fresh_videos:
                    out["videos"] = {"already_fresh": len(sampled)}
                else:
                    connector = ApifySocialConnector()
                    skipped = await connector.drop_disabled_platforms()  # the Admin -> Sources switches still apply
                    results = await connector.fetch_for_keywords(fresh_videos, ["tiktok", "youtube"], videos_per_phrase, budget)
                    videos: dict = {"switched_off": skipped, "already_fresh": len(sampled), "phrases": len(fresh_videos)}
                    for source, result in results.items():
                        videos[source] = {
                            "inserted": await insert_raw_signals(result.signals), "failed": result.failed,
                            "cost_usd": round(result.cost_usd, 4), "stale_dropped": result.stale_dropped,
                        }
                        out["cost_usd"] += result.cost_usd
                    out["videos"] = videos
            except ApifyBudgetReached as exc:
                out["videos"] = {"skipped": str(exc)}
            except Exception as exc:  # noqa: BLE001
                out["videos"] = {"failed": f"{type(exc).__name__}: {exc}"}

    await asyncio.gather(counters_part(), videos_part())
    out["cost_usd"] = round(out["cost_usd"], 4)
    return out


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


@celery_app.task(name="app.tasks.run_social_counters")
def run_social_counters() -> dict:
    return asyncio.run(track_run("collect_social_counters", _run_social_counters()))


async def _run_social_counters() -> dict:
    # Not a trend source (nothing goes to raw_signals), so no Admin -> Sources toggle: the env
    # switch is the kill switch, and apify_monthly_budget_usd is the spend stop.
    if not settings.social_counters_enabled:
        return {"skipped_disabled": True}
    if not settings.apify_api_token:
        return {"skipped_disabled": True, "reason": "social_counters_enabled but apify_api_token is not set"}
    from app.config import MARKET
    from app.connectors.apify_counters import ApifyBudgetReached, all_candidate_hashtags, collect, counter_hashtags

    if not settings.social_counters_instagram and not MARKET.tiktok:
        return {"skipped_disabled": True}  # India with Instagram switched off (app/config.py): TikTok is banned there, nothing to count

    await refresh_client_keywords()
    await refresh_market_keywords()  # the chart products' phrases, counted after the clients' own
    hashtags = counter_hashtags(await hashtag_sizes(all_candidate_hashtags()))
    if not hashtags:
        return {"hashtags": 0}
    # Runs every day, counts only what is due: never counted, or last counted `social_counters_refresh_days` ago. A hashtag
    # added on a Wednesday has its second count in 6 days, so growth shows a week sooner than with one fixed weekday.
    today = datetime.now(timezone.utc).date()
    last = await latest_counter_dates(hashtags)
    due = [h for h in hashtags if h not in last or (today - last[h]).days >= settings.social_counters_refresh_days]
    trending = settings.social_counters_trending and today.weekday() == 1  # the trending feed is not per hashtag: Tuesdays only
    if not due and not trending:
        return {"hashtags": len(hashtags), "due": 0}
    try:
        result = await collect(due, include_trending=trending)
    except ApifyBudgetReached as exc:  # shown as a failed run in Admin -> Monitoring on purpose
        return {"skipped_disabled": True, "reason": str(exc)}
    summary = {
        "hashtags": len(hashtags),
        "due": len(due),
        "inserted_counters": await insert_social_counters(result.counters),
        "inserted_trending": await insert_trending_hashtags(result.trending),
        "failed": result.failed,
        "cost_usd": round(result.cost_usd, 4),
        "monthly_usage_usd": result.monthly_usage_usd,
        **({"broken": result.broken} if result.broken else {}),  # fails the run (app/job_runs.py), whatever else was inserted
    }
    logger.info("social_counters: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_amazon_snapshots")
def run_amazon_snapshots() -> dict:
    return asyncio.run(track_run("collect_amazon_snapshots", _run_amazon_snapshots()))


async def _run_amazon_snapshots() -> dict:
    """What Amazon US shows for each client phrase (app/connectors/amazon_products.py), one snapshot per phrase about every
    `amazon_refresh_days` days. Not a trend source (nothing goes to raw_signals), so no Admin -> Sources row: the env flag, the Admin switch
    `amazon_snapshots` (platform_switches) and the daily search budget are its stops."""
    if not settings.amazon_snapshots_enabled:
        return {"skipped_disabled": True}
    if not settings.dataforseo_connector_enabled or not settings.dataforseo_login or not settings.dataforseo_password:
        return {"skipped_disabled": True, "reason": "amazon_snapshots_enabled but DataForSEO is not configured"}
    if not await switch_is_on("amazon_snapshots"):
        return {"skipped_disabled": True, "reason": SWITCHED_OFF_IN_ADMIN_REASON}
    from app.connectors.amazon_products import AmazonProductsConnector

    phrases = await client_seed_keywords()  # the clients' own products first
    # Rank tracker phase 3: the phrases clients track beyond their own products, behind their own switch, refresh and budget.
    extra = [p for p in await rank_phrases() if p not in set(phrases)] if await switch_is_on("rank_tracker_new_phrases") else []
    if not phrases and not extra:
        return {"phrases": 0}
    today = datetime.now(timezone.utc).date()
    last = await amazon_snapshot_dates(phrases + extra)
    due = [p for p in phrases if p not in last or (today - last[p]).days >= settings.amazon_refresh_days][: settings.amazon_max_phrases_per_run]
    rank_due = [p for p in extra if p not in last or (today - last[p]).days >= settings.amazon_rank_refresh_days][: settings.amazon_rank_max_phrases_per_run]
    if not due and not rank_due:
        return {"phrases": len(phrases), "due": 0}
    if due and not await try_reserve("dataforseo_amazon", settings.amazon_daily_search_budget, period="day", cost=len(due)):
        if not rank_due:
            return {"skipped_disabled": True, "reason": "the daily Amazon search budget is used up"}
        due = []
    if rank_due and not await try_reserve("dataforseo_amazon_rank", settings.amazon_rank_daily_budget, period="day", cost=len(rank_due)):
        rank_due = []
    if not due and not rank_due:
        return {"skipped_disabled": True, "reason": "the daily Amazon search budgets are used up"}
    result = await AmazonProductsConnector().fetch_for(due + rank_due, today)
    summary = {
        "phrases": len(phrases), "due": len(due), "rank_phrases_due": len(rank_due), "inserted": await insert_amazon_snapshots(result.rows),
        "sponsored": await insert_amazon_sponsored(result.sponsored), "related": await insert_amazon_related(result.related),
        "failed": result.failed[:10], "cost_usd": round(result.cost_usd, 4),
    }
    logger.info("amazon_snapshots: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_google_ranks")
def run_google_ranks() -> dict:
    return asyncio.run(track_run("collect_google_ranks", _run_google_ranks()))


async def _run_google_ranks() -> dict:
    """Google's organic results for the phrases of the clients that gave their website (app/connectors/google_serp.py), one read per phrase
    about every `google_rank_refresh_days` days. Paid, so the Admin switch `google_rank_tracker` is seeded OFF; it and the daily Redis budget
    are its stops."""
    if not settings.dataforseo_connector_enabled or not settings.dataforseo_login or not settings.dataforseo_password:
        return {"skipped_disabled": True, "reason": "DataForSEO is not configured"}
    if not await switch_is_on("google_rank_tracker"):
        return {"skipped_disabled": True, "reason": SWITCHED_OFF_IN_ADMIN_REASON}
    from app.connectors.google_serp import GoogleSerpConnector

    phrases = await google_phrases()
    if not phrases:
        return {"phrases": 0}
    today = datetime.now(timezone.utc).date()
    last = await google_serp_dates(phrases)
    due = [p for p in phrases if p not in last or (today - last[p]).days >= settings.google_rank_refresh_days][: settings.google_rank_max_phrases_per_run]
    if not due:
        return {"phrases": len(phrases), "due": 0}
    if not await try_reserve("dataforseo_google_rank", settings.google_rank_daily_budget, period="day", cost=len(due)):
        return {"skipped_disabled": True, "reason": "the daily Google search budget is used up"}
    result = await GoogleSerpConnector().fetch_for(due, today)
    summary = {"phrases": len(phrases), "due": len(due), "inserted": await insert_google_serps(result.rows), "failed": result.failed[:10],
               "cost_usd": round(result.cost_usd, 4)}
    logger.info("google_ranks: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_meta_ads")
def run_meta_ads() -> dict:
    return asyncio.run(track_run("collect_meta_ads", _run_meta_ads()))


async def _run_meta_ads() -> dict:
    """The brands running Meta ads for each client phrase (app/connectors/meta_ad_library.py), in the server's country, one search per
    phrase about every `meta_ads_refresh_days` days. Not a trend source (nothing goes to raw_signals): the env flag, the Admin switch
    `meta_ads` and the daily search budget are its stops."""
    if not settings.meta_ads_enabled:
        return {"skipped_disabled": True}
    if not settings.treg_token:
        return {"skipped_disabled": True, "reason": "meta_ads_enabled but TREG_TOKEN is not set"}
    if not await switch_is_on("meta_ads"):
        return {"skipped_disabled": True, "reason": SWITCHED_OFF_IN_ADMIN_REASON}
    from app.connectors.meta_ad_library import MetaAdLibraryConnector

    phrases = await client_seed_keywords()
    if not phrases:
        return {"phrases": 0}
    today = datetime.now(timezone.utc).date()
    last = await meta_ad_search_dates(phrases, settings.market)
    due = [p for p in phrases if p not in last or (today - last[p]).days >= settings.meta_ads_refresh_days]
    # The product scraper's free count (meta_ad_counts) says when a phrase has no active ads: no brands to list, so no paid search.
    no_ads = await phrases_without_meta_ads(due, settings.market, today - timedelta(days=settings.meta_ads_refresh_days))
    due = [p for p in due if p not in no_ads][: settings.meta_ads_max_phrases_per_run]
    if not due:
        return {"phrases": len(phrases), "due": 0, "no_ads_per_scraper": len(no_ads)}
    if not await try_reserve("treg_meta_ads", settings.meta_ads_daily_search_budget, period="day", cost=len(due)):
        return {"skipped_disabled": True, "reason": "the daily Meta ads search budget is used up"}
    result = await MetaAdLibraryConnector().fetch_for(due, today)
    summary = {
        "phrases": len(phrases), "due": len(due), "no_ads_per_scraper": len(no_ads), "searches": await insert_meta_ad_searches(result.searches),
        "ads": await insert_meta_ads(result.ads), "failed": result.failed[:10], "cost_usd": round(result.cost_usd, 4),
    }
    logger.info("meta_ads: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_amazon_reviews")
def run_amazon_reviews() -> dict:
    return asyncio.run(track_run("collect_amazon_reviews", _run_amazon_reviews()))


async def _run_amazon_reviews() -> dict:
    """Recent reviews of the best-selling Amazon listing of each client phrase (app/connectors/amazon_reviews.py), queued for the API worker to
    count into "what buyers say". Each phrase is read once per `amazon_reviews_refresh_days`. Not a trend source, so no Admin -> Sources row:
    the Admin switch `amazon_reviews` (seeded OFF, migration 0064), the daily review budget and the Apify monthly budget are its stops. A
    switched-off run returns without a reason on purpose: a feature nobody has turned on yet is not a problem to alert admins about."""
    if not settings.amazon_reviews_enabled:
        return {"skipped_disabled": True}
    if not settings.apify_api_token:
        return {"skipped_disabled": True, "reason": "amazon_reviews_enabled but apify_api_token is not set"}
    if not await switch_is_on("amazon_reviews"):
        return {"skipped_disabled": True}
    from app.connectors.amazon_reviews import fetch_reviews
    from app.connectors.apify_social import ApifyBudgetReached

    phrases = await client_seed_keywords()  # the clients' own products first
    if not phrases:
        return {"phrases": 0}
    today = datetime.now(timezone.utc).date()
    due = (await amazon_review_candidates(phrases, today, settings.amazon_reviews_refresh_days, settings.amazon_reviews_min_listing_reviews))[
        : settings.amazon_reviews_max_phrases_per_run
    ]
    if not due:
        return {"phrases": len(phrases), "due": 0}
    if not await try_reserve("apify_amazon_reviews", settings.amazon_reviews_daily_budget, period="day", cost=len(due) * settings.amazon_reviews_per_phrase):
        return {"skipped_disabled": True, "reason": "the daily Amazon reviews budget is used up"}
    try:
        result = await fetch_reviews(due, today)
    except ApifyBudgetReached as exc:  # shown as a skipped paid call in the batch alerts on purpose
        return {"skipped_disabled": True, "reason": str(exc)}
    summary = {
        "phrases": len(phrases), "due": len(due), "queued": await insert_review_samples(result.rows),
        "failed": result.failed[:10], "cost_usd": round(result.cost_usd, 4),
    }
    logger.info("amazon_reviews: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_amazon_bestsellers")
def run_amazon_bestsellers() -> dict:
    return asyncio.run(track_run("collect_amazon_bestsellers", _run_amazon_bestsellers()))


async def _run_amazon_bestsellers() -> dict:
    """The Amazon US Best Sellers charts (app/connectors/amazon_bestsellers.py), one snapshot per chart about every `amazon_bestsellers_refresh_days`
    days, for "best sellers in your market". Not a trend source (nothing goes to raw_signals), so no Admin -> Sources row: the env flag, the Admin
    switch `amazon_bestsellers` (platform_switches), the daily product budget and the Apify monthly budget are its stops."""
    if not settings.amazon_bestsellers_enabled:
        return {"skipped_disabled": True}
    if settings.market != "US":  # the chart codes were each checked on amazon.com only
        return {"skipped_disabled": True, "reason": f"the Best Sellers charts are not set up for {settings.market}"}
    if not settings.apify_api_token:
        return {"skipped_disabled": True, "reason": "amazon_bestsellers_enabled but apify_api_token is not set"}
    if not await switch_is_on("amazon_bestsellers"):
        return {"skipped_disabled": True}
    from app.connectors.amazon_bestsellers import CHARTS, fetch_bestsellers
    from app.connectors.apify_social import ApifyBudgetReached

    today = datetime.now(timezone.utc).date()
    wanted = await chosen_industries()  # only the charts of industries some client chose: all 22 would cost ~$2 a week of a $19 Apify month
    charts = [c for c in CHARTS if c.industry in wanted]
    last = await bestseller_snapshot_dates([c.key for c in charts])
    due = [c for c in charts if c.key not in last or (today - last[c.key]).days >= settings.amazon_bestsellers_refresh_days][
        : settings.amazon_bestsellers_max_lists_per_run
    ]
    if not due:
        return {"charts": len(charts), "due": 0}
    if not await try_reserve("apify_amazon_bestsellers", settings.amazon_bestsellers_daily_budget, period="day", cost=len(due) * settings.amazon_bestsellers_per_list):
        return {"skipped_disabled": True, "reason": "the daily Amazon Best Sellers budget is used up"}
    try:
        result = await fetch_bestsellers(due, today)
    except ApifyBudgetReached as exc:  # shown as a skipped paid call in the batch alerts on purpose
        return {"skipped_disabled": True, "reason": str(exc)}
    summary = {
        "charts": len(charts), "due": len(due), "inserted": await insert_bestseller_snapshots(result.rows),
        "failed": result.failed[:10], "cost_usd": round(result.cost_usd, 4),
    }
    logger.info("amazon_bestsellers: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_flipkart_listings")
def run_flipkart_listings() -> dict:
    return asyncio.run(track_run("collect_flipkart_listings", _run_flipkart_listings()))


async def _run_flipkart_listings() -> dict:
    """Flipkart category listings (app/connectors/flipkart.py), each category page about every `flipkart_refresh_days` days, into
    marketplace_listing_snapshots. Not a trend source (nothing goes to raw_signals), so no Admin -> Sources row: the env flag, the India market and
    the Admin switch `flipkart` (seeded OFF, migration 0095) are its stops. Free (our own fetch) unless a refused page falls back to Firecrawl."""
    if not settings.flipkart_collector_enabled:
        return {"skipped_disabled": True}
    if settings.market != "IN":
        return {"skipped_disabled": True, "reason": f"Flipkart is India only; this server's market is {settings.market}"}
    if not await switch_is_on("flipkart"):
        return {"skipped_disabled": True}
    from app.connectors import flipkart
    from app.db import insert_marketplace_listings, marketplace_snapshot_dates

    today = datetime.now(timezone.utc).date()
    cats = flipkart.categories()
    last = await marketplace_snapshot_dates(flipkart.MARKETPLACE, flipkart.COUNTRY, "category", [c["query"] for c in cats])
    due = [c for c in cats if c["query"] not in last or (today - last[c["query"]]).days >= settings.flipkart_refresh_days]
    if not due:
        return {"categories": len(cats), "due": 0}
    result = await flipkart.fetch_categories(due, today)
    summary = {"categories": len(cats), "due": len(due), "read": result.read, "inserted": await insert_marketplace_listings(result.rows),
               "products": len(result.rows), "failed": result.failed[:10], "firecrawl_credits": result.firecrawl_credits, "lean_retries": result.lean_retries}
    logger.info("flipkart_listings: %s", summary)
    return summary


@celery_app.task(name="app.tasks.run_scrape_feed")
def run_scrape_feed() -> dict:
    return asyncio.run(track_run("collect_scrape_feed", _run_scrape_feed()))


async def _run_scrape_feed() -> dict:
    """The product scraper's daily feed (app/connectors/scrape_feed.py): complete days from S3 into staged_raw_signals and
    marketplace_listing_snapshots, and the competitor store reads into competitor_product_snapshots and Admin -> Stores. Free (it reads
    our own bucket). Each server reads its own market's rows (US or IN). Its stops: SCRAPE_FEED_ENABLED, the Admin switch `scrape_feed`
    (seeded OFF, migration 0096), per source its Admin -> Sources row, and for the stores the Admin switch `firecrawl` (competitor stores)."""
    if not settings.scrape_feed_enabled:
        return {"skipped_disabled": True}
    if not (settings.scrape_feed_dir or settings.scrape_feed_bucket or settings.raw_archive_bucket):
        return {"skipped_disabled": True, "reason": "no SCRAPE_FEED_BUCKET, RAW_ARCHIVE_BUCKET or SCRAPE_FEED_DIR"}
    if not await switch_is_on("scrape_feed"):
        return {"skipped_disabled": True}
    from app.connectors import scrape_feed

    summary = await scrape_feed.collect(datetime.now(timezone.utc).date(), await enabled_in_admin(scrape_feed.STAGED_SOURCES),
                                        stores_on=await switch_is_on("firecrawl"))
    logger.info("scrape_feed: %s", summary)
    return summary


@celery_app.task(name="app.tasks.load_ondemand_job")
def load_ondemand_job(job_id: str) -> dict:
    """Called by apps/api (app/tasks/scrape_jobs.py) once the product scraper has published an on-demand job."""
    return asyncio.run(_load_ondemand_job(job_id))


async def _load_ondemand_job(job_id: str) -> dict:
    """The job's results into the snapshot tables (scrape_feed.load_ondemand), under the daily search feed's stops:
    SCRAPE_FEED_ENABLED, a feed location, the Admin switch `scrape_feed` and the Admin -> Sources row `scrape_search`."""
    from app.connectors import scrape_feed

    if not settings.scrape_feed_enabled or not (settings.scrape_feed_dir or settings.scrape_feed_bucket or settings.raw_archive_bucket):
        return {"status": "switched_off", "reason": "SCRAPE_FEED_ENABLED or the feed location is not set"}
    if not await switch_is_on("scrape_feed") or scrape_feed.staged_source(scrape_feed.SEARCH) not in await enabled_in_admin(scrape_feed.STAGED_SOURCES):
        return {"status": "switched_off", "reason": "the scrape feed or its search source is off in Admin"}
    summary = await scrape_feed.load_ondemand(job_id)
    logger.info("ondemand job %s: %s", job_id, summary)
    return summary


@celery_app.task(name="app.tasks.run_apify_social")
def run_apify_social() -> dict:
    return asyncio.run(track_run("collect_apify_social", _run_apify_social()))


async def _run_apify_social() -> dict:
    if not settings.apify_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.apify_social import ApifyBudgetReached, ApifySocialConnector

    try:
        connector = ApifySocialConnector()
    except RuntimeError as exc:
        logger.info("apify_social: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    await refresh_client_keywords()
    if settings.apify_client_keywords_only and not client_keywords():
        return {"skipped_disabled": True}  # nothing a client sells to search for yet: not a failure, not a row in Monitoring
    # Kill switch per platform: only platforms enabled in Admin -> Sources run.
    skipped = await connector.drop_disabled_platforms()
    summary: dict[str, dict] = {source: _DISABLED_IN_ADMIN for source in skipped}
    if not connector.platforms:
        return summary
    total_cost = 0.0
    try:
        fetched = await connector.fetch_all()
    except ApifyBudgetReached as exc:  # shown as a failed run in Admin -> Monitoring on purpose
        return {"skipped_disabled": True, "reason": str(exc)}
    for source, result in fetched.items():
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


@celery_app.task(name="app.tasks.run_apify_creator_roster")
def run_apify_creator_roster() -> dict:
    return asyncio.run(track_run("collect_apify_creator_roster", _run_apify_creator_roster()))


async def _run_apify_creator_roster() -> dict:
    """Collect recent public TikTok/YouTube search results for roster names."""
    if not settings.apify_connector_enabled:
        return {"skipped_disabled": True}
    from app.creator_roster import CREATOR_ROSTER_VERSION, search_seeds
    from app.connectors.apify_social import ApifyBudgetReached, ApifySocialConnector

    try:
        connector = ApifySocialConnector()
    except RuntimeError as exc:
        return {"skipped_disabled": True, "reason": str(exc)}
    seeds = search_seeds()
    if not seeds:
        return {"skipped_disabled": True, "reason": "creator roster is empty"}
    skipped = await connector.drop_disabled_platforms()
    summary: dict[str, dict] = {source: _DISABLED_IN_ADMIN for source in skipped}
    try:
        fetched = await connector.fetch_creator_roster(seeds)
    except ApifyBudgetReached as exc:
        return {"skipped_disabled": True, "reason": str(exc)}
    total_cost = 0.0
    for source, result in fetched.items():
        summary[source] = {
            "fetched": len(result.signals),
            "inserted": await insert_raw_signals(result.signals),
            "failed": result.failed,
            "cost_usd": round(result.cost_usd, 4),
            "query_set_version": CREATOR_ROSTER_VERSION,
        }
        total_cost += result.cost_usd
    summary["total_cost_usd"] = round(total_cost, 4)
    summary["monthly_usage_usd"] = connector.monthly_usage_usd
    return summary


@celery_app.task(name="app.tasks.run_creator_tracking")
def run_creator_tracking() -> dict:
    return asyncio.run(track_run("collect_creator_tracking", _run_creator_tracking()))


async def _run_creator_tracking() -> dict:
    """The newest posts of the approved e-commerce creators that are due (app/connectors/creator_tracking.py). The env flag, the Apify monthly
    budget and each run's dollar ceiling are its stops."""
    if not settings.creator_tracking_enabled:
        return {"skipped_disabled": True}
    if not settings.apify_api_token:
        return {"skipped_disabled": True, "reason": "creator_tracking_enabled but apify_api_token is not set"}
    from app.connectors.apify_social import ApifyBudgetReached
    from app.connectors.creator_tracking import ACTORS, track

    today = datetime.now(timezone.utc).date()
    due = {p: await due_creators(p, settings.creator_tracking_refresh_days, settings.creator_tracking_max_per_platform, today) for p in ACTORS}
    if not any(due.values()):
        return {"due": 0}
    try:
        result = await track(due, today)
    except ApifyBudgetReached as exc:
        return {"skipped_disabled": True, "reason": str(exc)}
    inserted = await insert_raw_signals(result.signals)
    await mark_creators_tracked(result.tracked_ids, today, result.followers)
    summary = {"due": {p: len(c) for p, c in due.items()}, "tracked": len(result.tracked_ids), "posts": len(result.signals), "inserted": inserted,
               "failed": result.failed[:10], "cost_usd": round(result.cost_usd, 4)}
    logger.info("creator_tracking: %s", summary)
    return summary
