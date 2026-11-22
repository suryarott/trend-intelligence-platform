"""The analysis that runs when a client uploads their products.

Today the data about a new product trickles in over many hours, as each scheduled collector comes round. This runs the whole
chain at once, in order, with progress and cost recorded on an `onboarding_runs` row so the client can watch it and the spend
is on record. The steps:

  products   read the products: their search phrases (the AI wrote them at upload), categories; tell the collectors
  history    Google Trends, five years, for each phrase               (forecasting engine, DataForSEO, ~$0.011 a phrase)
  volume     search volume and its trend for each phrase              (forecasting engine, DataForSEO)
  signals    related rising searches and keyword volumes             (ingestion engine, DataForSEO)
  social     hashtag counters and a sample of recent videos          (ingestion engine, Apify: bounded by its own budget)
  prices     follow each product's market, post the Google Shopping search (~$0.002 each)
  analysis   turn the new signals into trends, match them to the products, score opportunities and restock advice
  forecast   each product's demand forecast (or an early read, or "waiting for sales") and save it to the ledger

Reading the products comes first; every other step is independent of the others (each takes minutes waiting on a different provider)
and they run together, so a run takes as long as its slowest step, not the sum of all of them. Each step is isolated: one failing never
stops another. Paid steps share the run's budget (settings.onboarding_budget_usd) in fixed allowances, so running together cannot
spend more than running one after another could.
The engines are asked through app/engines.py; their task code is in apps/ingestion-engine and apps/forecasting-engine.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import engines
from app.engines import EngineTimeout
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import ForecastRule, Opportunity, OnboardingRun, Organization, Product, ProductPriceTracking, ScoringRule, TrendProductMapping
from app.plans import get_plan
from app.product_forecasts import forecast_product, load_inputs, save_weekly_forecast, today_utc
from app.switches import ANALYSIS, is_on

logger = logging.getLogger(__name__)

STEPS = [
    ("products", "Reading your products"),
    ("history", "Pulling Google search history"),
    ("volume", "Checking search volume"),
    ("signals", "Collecting market signals"),
    ("social", "Measuring social attention"),
    ("prices", "Checking competitor prices"),
    ("analysis", "Matching trends to your products"),
    ("forecast", "Forecasting"),
]
STALE_AFTER = timedelta(hours=2)  # a run still "running" after this was lost with its worker, however much progress it made
NO_PROGRESS_AFTER = timedelta(minutes=30)  # ... or after this long with no step starting or finishing (the slowest step waits 20 minutes)
PRICE_SEARCH_COST = 0.002
# What each paid step may spend. They run together, so each is given its share up front instead of "whatever is left when it starts"
# (which would let all of them spend the whole budget at once); social gets the rest of the budget, up to its own cap.
ALLOWANCES = {"history": 0.75, "volume": 0.1, "signals": 0.6, "prices": 0.25}
PRICE_POLLS, PRICE_POLL_SECONDS = 3, 25


@dataclass
class StepResult:
    status: str = "done"  # done | skipped | failed
    detail: str = ""
    cost: float = 0.0


@dataclass
class Context:
    org_id: uuid.UUID
    run_id: uuid.UUID
    budget: float
    spent: float = 0.0
    keywords: list[str] = field(default_factory=list)
    video_keywords: list[str] = field(default_factory=list)
    product_ids: list[uuid.UUID] = field(default_factory=list)
    caps: dict[str, float] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # the run row is rewritten whole, so steps finishing together must take turns

    @property
    def remaining(self) -> float:
        return max(0.0, self.budget - self.spent)

    def cap(self, step: str) -> float:
        """What this step may spend now: its allowance, and never more than the budget not yet spent."""
        return min(self.caps.get(step, self.budget), self.remaining)


# --- the run record -----------------------------------------------------------------------------------------------


async def analysis_paused(db) -> bool:
    """True while the analysis is switched off: by the environment flag or by the Admin switch (app/switches.py). New runs are refused, products
    are still saved, and the client is told (the upload's warning, the banner on the analysis panel)."""
    return not settings.onboarding_pipeline_enabled or not await is_on(db, ANALYSIS)


class RunRefused(Exception):
    """No new analysis: `reason` is "paused", "running", "client_limit" or "platform_limit"; `message` is for the person asking."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason, self.message = reason, message


def last_progress(run: OnboardingRun) -> datetime:
    """When a step of this run last started or finished (its creation if none has)."""
    stamps = [run.created_at]
    for step in run.steps or []:
        for key in ("started_at", "finished_at"):
            if step.get(key):
                stamps.append(datetime.fromisoformat(step[key]))
    return max(stamps)


def is_stale(run: OnboardingRun, now: datetime | None = None) -> bool:
    """A run still "running" that was lost with its worker (a deploy restarts it): too old, or no progress for a while."""
    now = now or datetime.now(timezone.utc)
    return run.status == "running" and (run.created_at < now - STALE_AFTER or last_progress(run) < now - NO_PROGRESS_AFTER)


async def platform_spend_last_day() -> float:
    """What the runs of the last 24 hours have spent across ALL clients (a run still going counted at its full budget). Reads through the
    cross-tenant role on a connection of its own: this runs in a worker, where a shared engine would be bound to another event loop."""
    engine = create_async_engine(settings.database_url_platform_admin, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            since = datetime.now(timezone.utc) - timedelta(hours=24)
            spent = case((OnboardingRun.status == "running", OnboardingRun.budget_usd), else_=OnboardingRun.spent_usd)
            return float(await db.scalar(select(func.coalesce(func.sum(spent), 0)).where(OnboardingRun.created_at >= since)) or 0)
    finally:
        await engine.dispose()


async def _insert_run(db, run: OnboardingRun) -> bool:
    """Adds the run; False when the database's one-running-per-client rule refused it (two starts at the same moment: the
    check below is not atomic, the unique index is). In a savepoint, so the caller's transaction survives."""
    try:
        async with db.begin_nested():
            db.add(run)
            await db.flush()
    except IntegrityError:
        return False
    return True


async def create_run(db, organization_id: uuid.UUID, trigger: str, upload_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None) -> OnboardingRun:
    """A new run. Raises RunRefused when an admin has paused the analysis (Admin switch), when one is already running for this
    organization, when this organization has used its runs for the last 24 hours, or when all clients together have spent the
    day's budget. Caller commits. The session has the tenant set."""
    if not await is_on(db, ANALYSIS):
        raise RunRefused("paused", "The analysis is paused by the platform for now. Your products are saved; try again later.")
    now = datetime.now(timezone.utc)
    for old in (await db.execute(select(OnboardingRun).where(OnboardingRun.status == "running"))).scalars().all():
        if is_stale(old, now):
            old.status, old.error, old.finished_at = "failed", "The analysis was interrupted (the worker stopped).", now
    await db.flush()
    if await db.scalar(select(func.count()).select_from(OnboardingRun).where(OnboardingRun.status == "running")):
        raise RunRefused("running", "An analysis is already running.")
    started = await db.scalar(select(func.count()).select_from(OnboardingRun).where(OnboardingRun.created_at >= now - timedelta(hours=24))) or 0
    if started >= settings.onboarding_runs_per_day:
        raise RunRefused("client_limit", f"The analysis has already run {started} times in the last 24 hours (the limit is {settings.onboarding_runs_per_day}). Try again tomorrow.")
    try:
        spent_today = await platform_spend_last_day()
    except Exception:  # noqa: BLE001 — a guard that cannot be read must not silently switch the analysis off (it did, 2026-10-07)
        logger.exception("could not read the platform's spend for the last 24 hours: starting the run; the per-client limit and the run's own budget still apply")
        spent_today = 0.0
    if spent_today + settings.onboarding_budget_usd > settings.onboarding_daily_budget_usd:
        raise RunRefused("platform_limit", "The analysis is paused for today. It will be available again tomorrow.")
    count = await db.scalar(select(func.count()).select_from(Product).where(Product.status != WATCH_STATUS)) or 0
    run = OnboardingRun(
        organization_id=organization_id, trigger=trigger, upload_id=upload_id, created_by=user_id, product_count=count,
        budget_usd=settings.onboarding_budget_usd,
        steps=[{"key": k, "label": label, "status": "pending", "detail": "", "cost_usd": 0.0} for k, label in STEPS],
    )
    if not await _insert_run(db, run):
        raise RunRefused("running", "An analysis is already running.")
    return run


async def _update(ctx: Context, index: int | None = None, **step_fields) -> None:
    async with ctx.lock, fresh_worker_session() as db:
        await set_tenant(db, ctx.org_id)
        run = await db.get(OnboardingRun, ctx.run_id)
        if run is None:
            return
        if index is not None:
            steps = [dict(s) for s in run.steps]
            steps[index].update(step_fields)
            run.steps = steps  # reassigned: JSONB changes are only seen when the value is replaced
        run.spent_usd = round(ctx.spent, 4)
        run.keywords = ctx.keywords
        await db.commit()


async def _finish(ctx: Context, status: str, error: str | None = None) -> None:
    async with fresh_worker_session() as db:
        await set_tenant(db, ctx.org_id)
        run = await db.get(OnboardingRun, ctx.run_id)
        if run is not None:
            run.status, run.error, run.finished_at, run.spent_usd = status, error, datetime.now(timezone.utc), round(ctx.spent, 4)
            await db.commit()


# --- the steps -----------------------------------------------------------------------------------------------------------


async def step_products(ctx: Context) -> StepResult:
    async with fresh_worker_session() as db:
        await set_tenant(db, ctx.org_id)
        products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS).order_by(Product.created_at))).scalars().all()
    if not products:
        return StepResult("skipped", "There are no products yet.")
    ctx.product_ids = [p.id for p in products]
    keywords: list[str] = []
    by_category: dict[str, str] = {}
    for p in products:
        kw = search_keyword(p)
        if not kw:
            continue
        if kw not in keywords:
            keywords.append(kw)
        by_category.setdefault((p.category or "other").lower(), kw)  # the first phrase of each category
    ctx.keywords = keywords[: settings.onboarding_max_keywords]
    diverse = [kw for kw in by_category.values() if kw in ctx.keywords]
    ctx.video_keywords = (diverse + [k for k in ctx.keywords if k not in diverse])[: settings.onboarding_video_keywords]
    note = ""
    try:  # the hourly job would do this too: now means the collectors' next run already knows these phrases
        from app.tasks.client_keywords import publish_client_seed_keywords

        await publish_client_seed_keywords()
    except Exception as exc:  # noqa: BLE001 — not fatal
        note = f" (could not tell the collectors yet: {type(exc).__name__})"
    unread = sum(1 for p in products if not (p.attributes or {}).get("search_query"))
    extra = f"; {unread} without an AI-written search phrase use their name" if unread else ""
    return StepResult("done", f"{len(products)} products, {len(ctx.keywords)} search phrases, {len(by_category)} categories{extra}{note}")


async def step_history(ctx: Context) -> StepResult:
    if not ctx.keywords:
        return StepResult("skipped", "No search phrases.")
    out = await engines.call_engine("forecasting", "app.tasks.run_market_trend_refresh_for", {"keywords": ctx.keywords, "max_cost_usd": ctx.cap("history")})
    good, bad = out.get("ok", 0) + out.get("broader", 0), out.get("failed", 0)
    parts = [f"{good} Google curves read"]
    if out.get("already_fresh"):
        parts.append(f"{out['already_fresh']} already up to date")
    if out.get("no_data"):
        parts.append(f"{out['no_data']} with too little search interest")
    if bad:
        parts.append(f"{bad} failed")
    if out.get("skipped_budget"):
        parts.append(f"{out['skipped_budget']} left for later (budget)")
    status = "failed" if bad and not good and not out.get("already_fresh") else "done"
    return StepResult(status, ", ".join(parts), float(out.get("cost_usd") or 0))


async def step_volume(ctx: Context) -> StepResult:
    if not ctx.keywords:
        return StepResult("skipped", "No search phrases.")
    out = await engines.call_engine("forecasting", "app.tasks.run_search_volume_for", {"keywords": ctx.keywords})
    if out.get("errors") and not out.get("fetched") and not out.get("already_fresh"):
        return StepResult("skipped" if "switched off" in str(out["errors"]) else "failed", str(out["errors"][0])[:200], float(out.get("cost_usd") or 0))
    detail = f"{out.get('fetched', 0)} fetched, {out.get('already_fresh', 0)} already up to date"
    if out.get("broader"):  # phrases nobody searches for in full are read through their broader phrases
        detail += f"; {out['broader']['phrases']} broader phrases checked for the ones with no searches"
    return StepResult("done", detail, float(out.get("cost_usd") or 0))


async def step_signals(ctx: Context) -> StepResult:
    if not ctx.keywords:
        return StepResult("skipped", "No search phrases.")
    out = await engines.call_engine("ingestion", "app.tasks.collect_for_keywords", {"keywords": ctx.keywords, "max_cost_usd": ctx.cap("signals")})
    trends, volumes = out.get("google_trends", {}), out.get("dataforseo_keywords", {})
    if "skipped" in trends and "skipped" in volumes:
        return StepResult("skipped", "The market-signal collectors are switched off.")
    detail = f"{trends.get('inserted', 0)} Google signals, {volumes.get('inserted', 0)} keyword signals"
    if volumes.get("already_known"):
        detail += f" ({volumes['already_known']} phrases already had theirs, not paid for again)"
    failed = [x for x in (trends.get("failed"), volumes.get("failed")) if x]
    return StepResult("failed" if failed and not trends.get("inserted") and not volumes.get("inserted") else "done", detail + (f"; problems: {failed[0]}" if failed else ""), float(out.get("cost_usd") or 0))


async def step_social(ctx: Context) -> StepResult:
    budget = ctx.cap("social")
    if budget <= 0:
        return StepResult("skipped", "No budget left for social data.")
    if not ctx.keywords:
        return StepResult("skipped", "No search phrases.")
    out = await engines.call_engine("ingestion", "app.tasks.collect_social_for_keywords", {"keywords": ctx.keywords, "video_keywords": ctx.video_keywords, "max_cost_usd": budget, "videos_per_phrase": settings.onboarding_videos_per_phrase})
    if out.get("note"):
        return StepResult("skipped", out["note"])
    counters, videos = out.get("counters", {}), out.get("videos", {})
    cost = float(out.get("cost_usd") or 0)  # counted whatever the rest of this step makes of the answer
    posted = sum(v.get("inserted", 0) for k, v in videos.items() if isinstance(v, dict) and k.startswith("apify_"))
    # a problem is text, or a list of texts (the engine lists each hashtag or item that came back empty)
    reasons = [r if isinstance(r, str) else "; ".join(str(x) for x in r)
               for r in (counters.get("skipped"), videos.get("skipped"), counters.get("failed"), videos.get("failed")) if r]
    for source, result in videos.items():
        if source.startswith("apify_") and isinstance(result, dict) and result.get("failed"):
            reasons.append(result["failed"] if isinstance(result["failed"], str) else "; ".join(str(x) for x in result["failed"]))
    if not counters.get("inserted") and not posted and reasons:
        return StepResult("skipped" if all("switched off" in r or "budget" in r.lower() for r in reasons) else "failed", reasons[0][:220], cost)
    detail = f"{counters.get('inserted', 0)} hashtag counts, {posted} recent videos sampled"
    reused = []  # a repeat run does not pay for what was collected a moment ago
    if counters.get("already_fresh"):
        reused.append(f"{counters['already_fresh']} hashtags already counted today")
    if videos.get("already_fresh"):
        reused.append(f"{videos['already_fresh']} phrases' videos already sampled in the last 3 days")
    notes = reused + reasons[:1]
    return StepResult("done", (detail + (f"; {'; '.join(notes)}" if notes else ""))[:400], cost)


def _merchant_api():
    """The Google Shopping client for the price step; tests replace this."""
    return None


async def step_prices(ctx: Context) -> StepResult:
    from app.pricing_markets import market_for
    from app.tasks import price_checks

    if not settings.competitor_pricing_enabled:
        return StepResult("skipped", "Competitor price tracking is switched off.")
    api = _merchant_api()
    posted, followed, spent, deferred_searches = 0, 0, 0.0, 0
    search_limit_reached = False
    keywords: set[str] = set()
    async with fresh_worker_session() as db:
        await set_tenant(db, ctx.org_id)
        org = await db.get(Organization, ctx.org_id)
        market = market_for(org.country)
        if market is None:
            return StepResult("skipped", f"Price comparison is not available for {org.country} yet.")
        tracked = {t.product_id for t in (await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))).scalars().all()}
        room = max(0, get_plan(org.plan).price_tracked - len(tracked))
        products = (await db.execute(select(Product).where(Product.id.in_(ctx.product_ids)).order_by(Product.created_at))).scalars().all()
        for product in products:
            keyword = search_keyword(product)
            if not keyword or product.id in tracked:
                continue
            if room <= 0:
                break
            if not search_limit_reached and ctx.cap("prices") - spent >= PRICE_SEARCH_COST:
                try:
                    row, new = await price_checks.ensure_reading(db, keyword, market.location_code, market.language_code, 7, api)
                    if new:
                        posted += 1
                        spent += float(row.cost_usd or PRICE_SEARCH_COST)
                        keywords.add(keyword)
                except price_checks.PriceCheckLimitError:
                    search_limit_reached = True
                    deferred_searches += 1
                except Exception as exc:  # noqa: BLE001 — one product's failure isolated
                    logger.warning("price search for %r failed; following it for a later retry: %s", keyword, exc)
                    deferred_searches += 1
            else:
                deferred_searches += 1
            db.add(ProductPriceTracking(
                product_id=product.id, organization_id=ctx.org_id, keyword=keyword, location_code=market.location_code,
                language_code=market.language_code, currency=market.currency,
            ))
            followed += 1
            room -= 1
        await db.commit()
    for _ in range(PRICE_POLLS if posted else 0):  # a Google Shopping search finishes in about a minute
        await asyncio.sleep(PRICE_POLL_SECONDS)
        await price_checks._poll(api)
        async with fresh_worker_session() as db:
            pending = await db.scalar(select(func.count()).select_from(price_checks.MerchantSearchPrice).where(price_checks.MerchantSearchPrice.status == "pending", price_checks.MerchantSearchPrice.keyword.in_(keywords)))
        if not pending:
            break
    if not followed:
        return StepResult("done", "Every product is already followed, or the daily limit was reached.", 0.0)
    detail = f"Following {followed} products' markets; {posted} searches posted"
    if deferred_searches:
        detail += f"; {deferred_searches} searches deferred until provider capacity is available"
    return StepResult("done", detail, spent)


async def _active_rules():
    async with fresh_worker_session() as db:
        rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        if rule is None:
            raise RuntimeError("No active scoring_rules version")
        forecast_rule = await db.scalar(select(ForecastRule).where(ForecastRule.active.is_(True)))
        external = forecast_rule.params_json.get("purchase_recommendation_external_adjustment") if forecast_rule else None
        return rule.version, rule.params_json, external


async def step_analysis(ctx: Context) -> StepResult:
    """The trends that exist -> matched to the products -> relevance, opportunities and restock advice: this organization's stages of
    the scheduled jobs, in the order they depend on each other. Turning NEW signals into trends (ingest, detection, classification,
    merging) is platform-wide work the hourly jobs already do. Run inline here it made one upload wait over 40 minutes on the first
    production run (a model call for each signal on the platform), so the new signals become trends at the next hourly run instead."""
    from app.tasks import mapping, opportunity, purchase_recommendation, relevance

    problems: list[str] = []

    async def attempt(label, coro):
        try:
            return await coro
        except Exception as exc:  # noqa: BLE001 — a later stage can still use what an earlier one left
            logger.exception("analysis stage %s failed", label)
            problems.append(f"{label}: {type(exc).__name__}")
            return None

    org = str(ctx.org_id)
    version, params, external = await _active_rules()
    await attempt("matching", mapping._map_products_for_org(org))
    await attempt("relevance", relevance._score_org(org, version, params))
    await attempt("opportunities", opportunity._score_org(org, version, params))
    await attempt("restock", purchase_recommendation._compute_org(org, version, params, external))

    async with fresh_worker_session() as db:
        await set_tenant(db, ctx.org_id)
        matched = await db.scalar(select(func.count(func.distinct(TrendProductMapping.product_id)))) or 0
        opps = await db.scalar(select(func.count()).select_from(Opportunity).where(Opportunity.status == "active")) or 0
    detail = f"{matched} of {len(ctx.product_ids)} products matched to market trends, {opps} active opportunities; new signals turn into trends within the hour"
    if problems:
        detail += f". Needs a look: {', '.join(problems)}"
    return StepResult("failed" if len(problems) >= 3 else "done", detail)


async def step_forecast(ctx: Context) -> StepResult:
    today = today_utc()
    made_on = today - timedelta(days=today.weekday())
    ready = early = waiting = 0
    async with fresh_worker_session() as db:
        await set_tenant(db, ctx.org_id)
        rows, stockouts = await load_inputs(db, ctx.product_ids)
        for product_id in ctx.product_ids:
            result = forecast_product(rows, stockouts, product_id, today)
            if result["state"] == "ready":
                await save_weekly_forecast(db, ctx.org_id, product_id, result, made_on)
                ready += 1
            elif result.get("early"):
                await save_weekly_forecast(db, ctx.org_id, product_id, {**result["early"], "state": "ready"}, made_on)
                early += 1
            else:
                waiting += 1
        await db.commit()
    detail = f"{ready} with a forecast, {early} early reads, {waiting} waiting for sales"
    return StepResult("done", detail + (". Upload your sales history to unlock the rest." if waiting else ""))


HANDLERS = {
    "products": step_products, "history": step_history, "volume": step_volume, "signals": step_signals, "social": step_social,
    "prices": step_prices, "analysis": step_analysis, "forecast": step_forecast,
}


# --- the run ------------------------------------------------------------------------------------------------------------


async def run_pipeline(organization_id: uuid.UUID, run_id: uuid.UUID) -> dict:
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        run = await db.get(OnboardingRun, run_id)
        if run is None or run.status != "running":
            return {"skipped": "no running analysis with that id"}
        budget = float(run.budget_usd)
    ctx = Context(org_id=organization_id, run_id=run_id, budget=budget)
    scale = min(1.0, budget / sum(ALLOWANCES.values()))  # a budget below the shares' sum shrinks them in proportion, so it still holds
    ctx.caps = {key: share * scale for key, share in ALLOWANCES.items()}
    ctx.caps["social"] = max(0.0, min(settings.onboarding_social_budget_usd, budget - sum(ctx.caps.values())))
    outcomes: dict[str, str] = {}

    async def run_step(index: int, key: str) -> None:
        await _update(ctx, index, status="running", started_at=datetime.now(timezone.utc).isoformat())
        if key != "products" and not ctx.product_ids:
            result = StepResult("skipped", "No products to analyse yet.")
        else:
            try:
                result = await HANDLERS[key](ctx)
            except EngineTimeout as exc:
                # the engine keeps working after we stop waiting, and a paid step may keep spending: count the step at its whole allowance
                # (an upper bound, so the run's cost and the platform's daily guard never under-count) instead of recording $0
                logger.warning("onboarding step %s timed out: %s", key, exc)
                allowance = ctx.caps.get(key, 0.0)
                note = f" Counted at its full allowance (${allowance:.2f}): it may have kept spending." if allowance > 0 else ""
                result = StepResult("failed", f"{exc}.{note}"[:300], allowance)
            except Exception as exc:  # noqa: BLE001 — one step never stops another
                logger.exception("onboarding step %s failed", key)
                result = StepResult("failed", f"{type(exc).__name__}: {exc}"[:300])
        ctx.spent += result.cost
        outcomes[key] = result.status
        await _update(ctx, index, status=result.status, detail=result.detail, cost_usd=round(result.cost, 4), finished_at=datetime.now(timezone.utc).isoformat())

    await run_step(0, "products")  # the others need the products and their search phrases
    await asyncio.gather(*(run_step(i, key) for i, (key, _label) in enumerate(STEPS) if key != "products"))
    failed = sum(1 for status in outcomes.values() if status == "failed")
    done = failed < len(STEPS)
    await _finish(ctx, "completed" if done else "failed", None if done else "Every step failed.")
    return {"status": "completed" if done else "failed", "spent_usd": round(ctx.spent, 4), "failed_steps": failed}
