"""The analysis that runs after a client uploads products (app/pipeline.py), against the database with the two engines and the
paid price search faked: every step is recorded with its cost and detail, a failing step never stops the next, the run's budget
is handed down to the paid steps, one run at a time per client, and the screen's three endpoints (app/routers/pipeline.py)."""

import asyncio
import json
import time
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import engines, pipeline
from app.auth.session import issue_app_token
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.engines import EngineError
from app.models import OnboardingRun
import app.worker  # noqa: F401 — loads the task modules in the order the worker does (detection alone is a circular import)
from app.tasks import detection, mapping, onboarding, opportunity, price_checks, purchase_recommendation, relevance

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
GOOD = {
    "app.tasks.run_market_trend_refresh_for": {"ok": 3, "broader": 0, "failed": 0, "no_data": 0, "cost_usd": 0.033},
    "app.tasks.run_search_volume_for": {"fetched": 3, "already_fresh": 0, "errors": [], "cost_usd": 0.02},
    "app.tasks.collect_for_keywords": {"google_trends": {"inserted": 3}, "dataforseo_keywords": {"inserted": 6}, "cost_usd": 0.05},
    "app.tasks.collect_social_for_keywords": {"counters": {"inserted": 6}, "videos": {"apify_tiktok": {"inserted": 30}, "apify_youtube": {"inserted": 30}}, "cost_usd": 0.9},
}


class FakeEngines:
    """Stands in for app.engines.call_engine: answers by task name and remembers what it was asked."""

    def __init__(self, **answers):
        self.answers = {**GOOD, **answers}
        self.calls: list[tuple[str, dict]] = []

    async def __call__(self, engine, task, kwargs, timeout=None):
        self.calls.append((task, kwargs))
        out = self.answers[task]
        if isinstance(out, Exception):
            raise out
        return out

    def asked(self, task):
        return [kw for t, kw in self.calls if t == task]


@pytest.fixture
def quiet(monkeypatch):
    """No paid prices, no real analysis, no hourly-job side effects: each test turns on only what it checks."""
    monkeypatch.setattr(settings, "competitor_pricing_enabled", False)
    monkeypatch.setattr(settings, "onboarding_budget_usd", 3.0)
    monkeypatch.setattr(settings, "onboarding_social_budget_usd", 2.0)

    async def noop(*a, **k):
        return {}

    monkeypatch.setattr("app.tasks.client_keywords.publish_client_seed_keywords", noop)

    async def analysis(ctx):
        return pipeline.StepResult("done", "stubbed")

    monkeypatch.setitem(pipeline.HANDLERS, "analysis", analysis)


@pytest.fixture
def engines_ok(monkeypatch):
    fake = FakeEngines()
    monkeypatch.setattr(engines, "call_engine", fake)
    return fake


@pytest.fixture
async def world(admin_conn, make_org):
    cleanup: list[str] = []

    async def product(org_id, name, category, phrase=None, weeks=0, weekly=60, price=None):
        attrs = {"search_query": [phrase]} if phrase else {}
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status, category, price, attributes) VALUES ($1, $2, $3, 'manual', 'active', $4, $5, $6::jsonb) RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}", category, price, json.dumps(attrs))
        start = THIS_MONDAY - timedelta(weeks=weeks)
        for w in range(weeks):
            for d in range(7):
                day = start + timedelta(weeks=w, days=d)
                await admin_conn.execute(
                    "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                    org_id, pid, day, weekly // 7 + (1 if d < weekly % 7 else 0), f"{pid}:{w}:{d}")
        return pid

    async def user(org_id, role="client_admin"):
        uid = await admin_conn.fetchval(
            "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
            org_id, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
        return issue_app_token(uid, org_id, role)

    async def new_run(org_id, trigger="catalog_upload"):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            try:
                run = await pipeline.create_run(db, org_id, trigger)
            except pipeline.RunRefused:
                return None
            run_id = run.id
            await db.commit()
        return run_id

    async def run_row(org_id, run_id):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await db.get(OnboardingRun, run_id)

    def remember(keyword=None, tag=None):
        if keyword:
            cleanup.append(f"DELETE FROM keyword_market_trends WHERE keyword = '{keyword}'")
            cleanup.append(f"DELETE FROM keyword_search_volume WHERE keyword = '{keyword}'")
            cleanup.append(f"DELETE FROM keyword_seasonal_outlook WHERE keyword = '{keyword}'")
            cleanup.append(f"DELETE FROM staged_raw_signals WHERE query = '{keyword}'")
        if tag:
            cleanup.append(f"DELETE FROM social_hashtag_counters WHERE hashtag = '{tag}'")

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "user": staticmethod(user), "new_run": staticmethod(new_run),
                         "run_row": staticmethod(run_row), "remember": staticmethod(remember)})
    for sql in cleanup:
        await admin_conn.execute(sql)


def steps(row):
    return {s["key"]: s for s in row.steps}


# --- the run ----------------------------------------------------------------------------------------------------------------


async def test_a_run_records_every_step_with_its_cost_and_what_each_engine_was_asked(world, quiet, engines_ok):
    org = await world.org()
    for name, cat, phrase in [("Yoga Mat", "Fitness", "Yoga Mat"), ("Resistance Bands", "Fitness", "resistance  bands"), ("Dog Bed", "Pets", "dog bed"), ("Phone Case", None, None)]:
        await world.product(org, name, cat, phrase)
    run_id = await world.new_run(org)

    result = await pipeline.run_pipeline(org, run_id)

    row = await world.run_row(org, run_id)
    assert row.status == "completed" and row.finished_at and result["status"] == "completed"
    got = steps(row)
    assert [s["status"] for s in row.steps] == ["done", "done", "done", "done", "done", "skipped", "done", "done"]
    assert got["history"]["detail"].startswith("3 Google curves read") and got["social"]["detail"] == "6 hashtag counts, 60 recent videos sampled"
    assert got["products"]["detail"].startswith("4 products, 4 search phrases") and "1 without an AI-written search phrase" in got["products"]["detail"]
    assert float(row.spent_usd) == pytest.approx(0.033 + 0.02 + 0.05 + 0.9) and row.keywords == ["yoga mat", "resistance bands", "dog bed", "phone case"]
    assert [round(s["cost_usd"], 3) for s in row.steps] == [0, 0.033, 0.02, 0.05, 0.9, 0, 0, 0]
    # one video keyword per category first (Fitness, Pets, "other"), then the rest
    social_call = engines_ok.asked("app.tasks.collect_social_for_keywords")[0]
    assert social_call["video_keywords"] == ["yoga mat", "dog bed", "phone case", "resistance bands"]
    assert social_call["videos_per_phrase"] == settings.onboarding_videos_per_phrase == 8


async def test_each_paid_step_gets_its_share_of_the_budget_up_front_because_they_run_together(world, quiet, engines_ok, monkeypatch):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.run_market_trend_refresh_for"] = {"ok": 1, "cost_usd": 0.7}
    engines_ok.answers["app.tasks.collect_for_keywords"] = {"google_trends": {"inserted": 1}, "dataforseo_keywords": {"inserted": 1}, "cost_usd": 0.6}
    run_id = await world.new_run(org)

    await pipeline.run_pipeline(org, run_id)

    assert engines_ok.asked("app.tasks.run_market_trend_refresh_for")[0]["max_cost_usd"] == 0.75  # a step never gets more than its own cap
    assert engines_ok.asked("app.tasks.collect_for_keywords")[0]["max_cost_usd"] == pytest.approx(0.6)
    # social gets what the others' allowances leave of the budget (3.00 - 0.75 - 0.10 - 0.60 - 0.25), under its own 2.00 cap: the steps run
    # together, so none of them can wait to see what the others spent
    assert engines_ok.asked("app.tasks.collect_social_for_keywords")[0]["max_cost_usd"] == pytest.approx(1.3)
    assert sum(pipeline.ALLOWANCES.values()) + 1.3 == pytest.approx(settings.onboarding_budget_usd)  # the shares add up to the budget, not past it

    # a run whose budget is spent skips the social step instead of calling Apify
    engines_ok.calls.clear()
    monkeypatch.setattr(settings, "onboarding_budget_usd", 1.0)
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    social = steps(await world.run_row(org, run_id))["social"]
    assert social["status"] == "skipped" and "budget" in social["detail"].lower() and not engines_ok.asked("app.tasks.collect_social_for_keywords")


async def test_the_signals_step_says_when_phrases_already_had_their_keyword_signal(world, quiet, engines_ok):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.collect_for_keywords"] = {"google_trends": {"inserted": 0}, "dataforseo_keywords": {"inserted": 0, "already_known": 15, "cost_usd": 0.0}, "cost_usd": 0.0}
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    signals = steps(await world.run_row(org, run_id))["signals"]
    assert signals["status"] == "done"  # not "skipped": that word means the collectors are switched off
    assert signals["detail"] == "0 Google signals, 0 keyword signals (15 phrases already had theirs, not paid for again)"


async def test_a_failing_step_is_recorded_and_the_next_steps_still_run(world, quiet, engines_ok):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.run_market_trend_refresh_for"] = EngineError("the forecasting engine did not answer within 900 seconds")
    engines_ok.answers["app.tasks.collect_for_keywords"] = {"google_trends": {"failed": "HTTP 500"}, "dataforseo_keywords": {}, "cost_usd": 0}
    run_id = await world.new_run(org)

    await pipeline.run_pipeline(org, run_id)

    row = await world.run_row(org, run_id)
    got = steps(row)
    assert row.status == "completed"
    assert got["history"]["status"] == "failed" and "did not answer" in got["history"]["detail"]
    assert got["signals"]["status"] == "failed" and "HTTP 500" in got["signals"]["detail"]
    assert got["volume"]["status"] == got["social"]["status"] == got["forecast"]["status"] == "done"


async def test_social_data_that_is_switched_off_or_over_budget_is_skipped_not_failed(world, quiet, engines_ok):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.collect_social_for_keywords"] = {"counters": {"skipped": "switched off"}, "videos": {"skipped": "Apify budget reached"}, "cost_usd": 0}
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    assert steps(await world.run_row(org, run_id))["social"]["status"] == "skipped"


async def test_a_repeat_run_says_what_it_did_not_pay_for_again(world, quiet, engines_ok):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.collect_social_for_keywords"] = {
        "counters": {"inserted": 0, "already_fresh": 12}, "videos": {"already_fresh": 6}, "cost_usd": 0}
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    social = steps(await world.run_row(org, run_id))["social"]
    assert social["status"] == "done" and social["cost_usd"] == 0
    assert social["detail"] == "0 hashtag counts, 0 recent videos sampled; 12 hashtags already counted today; 6 phrases' videos already sampled in the last 3 days"


async def test_a_social_answer_with_lists_of_problems_is_shown_and_its_cost_still_counted(world, quiet, engines_ok):
    """The first production run failed this step on a TypeError (the engine lists each empty hashtag) and recorded $0 for what it spent."""
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.collect_social_for_keywords"] = {
        "counters": {"inserted": 22, "failed": ["instagram: 5 of 15 hashtags returned no counts"]},
        "videos": {"apify_tiktok": {"inserted": 30, "failed": ["1 item(s) failed to parse"]}, "apify_youtube": {"inserted": 29, "failed": []}}, "cost_usd": 0.6526}
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    row = await world.run_row(org, run_id)
    social = steps(row)["social"]
    assert social["status"] == "done" and social["cost_usd"] == pytest.approx(0.6526)
    assert social["detail"] == "22 hashtag counts, 59 recent videos sampled; instagram: 5 of 15 hashtags returned no counts"

    engines_ok.answers["app.tasks.collect_social_for_keywords"] = {"counters": {"failed": ["instagram: nothing came back"]}, "videos": {"failed": "boom"}, "cost_usd": 0.12}
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    social = steps(await world.run_row(org, run_id))["social"]
    assert social["status"] == "failed" and social["detail"] == "instagram: nothing came back" and social["cost_usd"] == pytest.approx(0.12)


async def test_with_no_products_every_step_says_so_and_no_engine_is_called(world, quiet, engines_ok):
    org = await world.org()
    run_id = await world.new_run(org)

    await pipeline.run_pipeline(org, run_id)

    row = await world.run_row(org, run_id)
    assert row.status == "completed" and {s["status"] for s in row.steps} == {"skipped"} and row.product_count == 0
    assert engines_ok.calls == [] and float(row.spent_usd) == 0


async def test_a_run_that_is_not_running_is_left_alone(world, quiet, engines_ok):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    engines_ok.calls.clear()
    assert (await pipeline.run_pipeline(org, run_id)) == {"skipped": "no running analysis with that id"} and engines_ok.calls == []


async def test_forecast_step_saves_ready_and_early_reads_and_counts_those_waiting(world, quiet, engines_ok, admin_conn):
    org = await world.org()
    ready = await world.product(org, "Ready", "Fitness", "ready thing", weeks=30)
    early = await world.product(org, "Early", "Pets", "early thing", weeks=6)
    await world.product(org, "Nothing", "Home", "nothing yet", weeks=0)
    run_id = await world.new_run(org)

    await pipeline.run_pipeline(org, run_id)

    detail = steps(await world.run_row(org, run_id))["forecast"]["detail"]
    assert detail.startswith("1 with a forecast, 1 early reads, 1 waiting for sales") and "Upload your sales history" in detail
    rows = await admin_conn.fetch("SELECT product_id, basis, count(*) AS n FROM product_forecasts WHERE organization_id = $1 GROUP BY 1, 2", org)
    assert {(r["product_id"], r["basis"]) for r in rows} == {(ready, "own"), (early, "early")}


# --- the analysis step -----------------------------------------------------------------------------------------------------


async def test_analysis_runs_only_this_clients_stages_in_order_and_one_failure_does_not_stop_the_rest(world, monkeypatch):
    org = await world.org()
    pid = await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    order: list[str] = []

    # platform-wide detection belongs to the hourly jobs: calling any of these here is a failure
    for name in ("_ingest", "_detect_trends", "_classify_trends", "_dedup_trends"):
        monkeypatch.setattr(detection, name, lambda *a, _n=name: _record(order, "PLATFORM-WIDE" + _n))
    monkeypatch.setattr(mapping, "_map_products_for_org", lambda o: _record(order, "map", boom=True))
    monkeypatch.setattr(relevance, "_score_org", lambda o, v, p: _record(order, "relevance"))
    monkeypatch.setattr(opportunity, "_score_org", lambda o, v, p: _record(order, "opportunity"))
    monkeypatch.setattr(purchase_recommendation, "_compute_org", lambda o, v, p, e: _record(order, "restock"))

    out = await pipeline.step_analysis(pipeline.Context(org_id=org, run_id=uuid.uuid4(), budget=3.0, product_ids=[pid]))

    assert order == ["map", "relevance", "opportunity", "restock"]
    assert out.status == "done" and out.detail.startswith("0 of 1 products matched") and "Needs a look: matching: RuntimeError" in out.detail
    assert "within the hour" in out.detail


async def _record(order, name, result=None, boom=False):
    order.append(name)
    if boom:
        raise RuntimeError("nope")
    return result or {}


# --- following each product's market (paid Google Shopping search) -------------------------------------------------------------


async def test_prices_step_follows_each_products_market_and_counts_the_searches_it_paid_for(world, monkeypatch, admin_conn):
    from test_price_checks import FakeDataForSEO  # the same fake as the price-check tests (a real captured response)
    from app.connectors import dataforseo_merchant as merchant

    org = await world.org()
    phrases = [f"cricket bat {uuid.uuid4().hex[:8]}" for _ in range(2)]
    pids = [await world.product(org, f"Bat {i}", "Sports", p, price=65.39) for i, p in enumerate(phrases)]
    monkeypatch.setattr(settings, "competitor_pricing_enabled", True)
    monkeypatch.setattr(settings, "competitor_pricing_markets", "US")
    monkeypatch.setattr(settings, "price_checks_per_day", 10_000)
    monkeypatch.setattr(settings, "dataforseo_login", "x")
    monkeypatch.setattr(settings, "dataforseo_password", "y")
    monkeypatch.setattr(pipeline, "PRICE_POLL_SECONDS", 0)
    fake = FakeDataForSEO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    monkeypatch.setattr(price_checks, "MerchantAPI", lambda: merchant.MerchantAPI(client))
    ctx = pipeline.Context(org_id=org, run_id=uuid.uuid4(), budget=3.0, product_ids=pids)
    try:
        out = await pipeline.step_prices(ctx)
        assert out.status == "done" and out.detail == "Following 2 products' markets; 2 searches posted" and out.cost == pytest.approx(0.004)
        assert sorted(p["keyword"] for p in fake.posted) == sorted(phrases)
        assert await admin_conn.fetchval("SELECT count(*) FROM product_price_tracking WHERE organization_id = $1 AND status = 'active'", org) == 2
        # a second run finds them already followed and pays for nothing
        again = await pipeline.step_prices(ctx)
        assert again.cost == 0 and len(fake.posted) == 2
    finally:
        for p in phrases:
            await admin_conn.execute("DELETE FROM merchant_search_prices WHERE keyword = $1", p)


async def test_prices_step_with_no_budget_left_follows_the_product_but_pays_for_no_search(world, monkeypatch, admin_conn):
    """The product joins the weekly price check; its first search waits for that check instead of this run's budget."""
    org = await world.org()
    pid = await world.product(org, "Bat", "Sports", f"cricket bat {uuid.uuid4().hex[:8]}", price=10)
    monkeypatch.setattr(settings, "competitor_pricing_enabled", True)
    out = await pipeline.step_prices(pipeline.Context(org_id=org, run_id=uuid.uuid4(), budget=1.0, spent=0.999, product_ids=[pid]))
    assert out.cost == 0 and out.detail.endswith("0 searches posted; 1 searches deferred until provider capacity is available")
    assert await admin_conn.fetchval("SELECT count(*) FROM product_price_tracking WHERE organization_id = $1", org) == 1


# --- one run at a time, and the upload hook --------------------------------------------------------------------------------


async def test_only_one_run_at_a_time_and_a_lost_one_is_expired_after_two_hours(world, admin_conn):
    org = await world.org()
    first = await world.new_run(org)
    assert first is not None and await world.new_run(org) is None
    await admin_conn.execute("UPDATE onboarding_runs SET created_at = now() - interval '3 hours' WHERE id = $1", first)
    second = await world.new_run(org)
    assert second is not None and second != first
    old = await world.run_row(org, first)
    assert old.status == "failed" and "interrupted" in old.error and old.finished_at


async def test_runs_of_different_clients_do_not_block_each_other_or_leak(world, admin_conn):
    a, b = await world.org(), await world.org()
    ra, rb = await world.new_run(a), await world.new_run(b)
    assert ra and rb and (await world.run_row(a, rb)) is None


async def test_starting_a_run_queues_the_task_once_and_does_nothing_when_switched_off(world, monkeypatch):
    org = await world.org()
    queued = []
    monkeypatch.setattr(onboarding.run_onboarding_pipeline_task, "delay", lambda *a: queued.append(a))
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", False)
    assert await onboarding.start_onboarding_run(org, "catalog_upload") is None and queued == []
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    run_id = await onboarding.start_onboarding_run(org, "catalog_upload")
    assert run_id and queued == [(str(org), str(run_id))]
    assert await onboarding.start_onboarding_run(org, "catalog_upload") is None and len(queued) == 1  # already running


# --- the endpoints ----------------------------------------------------------------------------------------------------------


async def test_latest_is_null_until_a_run_exists_and_a_lost_run_shows_as_failed(world, asgi_app, admin_conn):
    org = await world.org()
    token = await world.user(org, "viewer")
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/pipeline/latest", headers=h)).json() is None
        run_id = await world.new_run(org)
        body = (await client.get("/pipeline/latest", headers=h)).json()
        assert body["id"] == str(run_id) and body["status"] == "running" and len(body["steps"]) == 8 and body["budget_usd"] == 3.0
        await admin_conn.execute("UPDATE onboarding_runs SET created_at = now() - interval '3 hours' WHERE id = $1", run_id)
        lost = (await client.get("/pipeline/latest", headers=h)).json()
        assert lost["status"] == "failed" and lost["error"] == "The analysis was interrupted."


async def test_viewers_cannot_start_a_run_managers_can_and_a_second_one_is_refused(world, asgi_app, monkeypatch):
    org = await world.org()
    viewer, manager = await world.user(org, "viewer"), await world.user(org, "client_manager")
    queued = []
    monkeypatch.setattr(onboarding.run_onboarding_pipeline_task, "delay", lambda *a: queued.append(a))
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
        assert (await client.post("/pipeline/run", headers=h(viewer))).status_code == 403
        ok = await client.post("/pipeline/run", headers=h(manager))
        assert ok.status_code == 202 and ok.json()["status"] == "running" and ok.json()["trigger"] == "manual" and len(queued) == 1
        assert (await client.post("/pipeline/run", headers=h(manager))).status_code == 409 and len(queued) == 1
        monkeypatch.setattr(settings, "onboarding_pipeline_enabled", False)
        assert (await client.post("/pipeline/run", headers=h(manager))).status_code == 503


# --- what the screen shows ------------------------------------------------------------------------------------------------


async def test_insights_put_each_products_market_search_volume_virality_forecast_and_trend_matches_in_one_row(world, asgi_app, admin_conn, make_trend):
    org, other = await world.org(), await world.org()
    kw = f"yoga mat {uuid.uuid4().hex[:6]}"
    tag = "".join(c for c in kw if c.isalnum())
    world.remember(kw, tag)
    mine = await world.product(org, "Yoga Mat", "Fitness", kw, weeks=30, weekly=40, price=30)
    await world.product(org, "Mystery Box", "Home", f"mystery box {uuid.uuid4().hex[:6]}")  # nothing collected for it yet
    await world.product(other, "Someone else's product", "Fitness", kw)
    await admin_conn.execute(
        "INSERT INTO keyword_market_trends (keyword, status, source, score, direction, metrics, series) VALUES ($1, 'ok', 'dataforseo', 72.5, 'rising', $2::jsonb, $3::jsonb)",
        kw, json.dumps({"momentum_4w": 18.0, "yoy": 40.0, "read_as": "Rising"}), json.dumps([[f"2026-0{m}-01", 40 + m] for m in range(1, 8)]))
    await admin_conn.execute("INSERT INTO keyword_search_volume (keyword, search_volume, search_volume_growth_pct) VALUES ($1, 33100, 12.5)", kw)
    for days_ago, posts in ((10, 100_000), (0, 120_000)):
        await admin_conn.execute("INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES ('tiktok', $1, $2, current_date - $3::int)", tag, posts, days_ago)
    for i in range(4):
        await admin_conn.execute(
            "INSERT INTO staged_raw_signals (source, external_id, raw_text, query, published_at, metrics) VALUES ('apify_tiktok', $1, 'video', $2, now() - interval '2 days', $3::jsonb)",
            f"v-{uuid.uuid4()}", kw, json.dumps({"views": 200_000, "likes": 9000, "comments": 500, "shares": 500}))
    slower = f"water bottle {uuid.uuid4().hex[:6]}"  # another phrase we track, slower: the yoga mat ranks above it
    world.remember(slower)
    for i in range(3):
        await admin_conn.execute(
            "INSERT INTO staged_raw_signals (source, external_id, raw_text, query, published_at, metrics) VALUES ('apify_youtube', $1, 'video', $2, now() - interval '2 days', $3::jsonb)",
            f"v-{uuid.uuid4()}", slower, json.dumps({"views": 20_000}))
    trend = await make_trend("yoga mat revival")
    await admin_conn.execute("INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) VALUES ($1, $2, $3, 0.9, 0.9, 0.5, 1.0)", trend, mine, org)
    score_id = await admin_conn.fetchval(
        "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, scoring_rules_version, computed_at) VALUES ($1, $2, 60, 70, 61, 'v3', now()) RETURNING id", trend, org)
    await admin_conn.execute("INSERT INTO opportunities (trend_relevance_score_id, trend_id, organization_id, action) VALUES ($1, $2, $3, 'TEST')", score_id, trend, org)
    token = await world.user(org, "viewer")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        body = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()

    rows = {r["name"]: r for r in body["products"]}
    assert set(rows) == {"Yoga Mat", "Mystery Box"}  # the other client's product is not shown
    mat = rows["Yoga Mat"]
    assert mat["market"]["score"] == 72.5 and mat["market"]["direction"] == "rising" and len(mat["market"]["curve"]) == 7
    assert mat["volume"] == {"monthly": 33100, "growth_pct": 12.5, "read_as": None}
    reach, momentum = mat["social"]["reach"], mat["social"]["momentum"]
    assert (reach["views_per_day"], reach["videos"], reach["rank"]) == (100_000, 4, 1) and reach["of"] >= 2  # 200,000 views in 2 days, first of those we track
    assert reach["tiktok_posts"] == 120_000 and reach["measured_on"] == str(date.today())
    assert momentum["primary"] == "tiktok" and momentum["growth_pct"]["tiktok"] == pytest.approx(13.6, abs=0.1)  # 100,000 -> 120,000 in 10 days
    assert not ({"score", "label"} & set(mat["social"]))  # measured, not judged
    assert mat["forecast"]["state"] == "ready" and mat["forecast"]["basis"] == "own" and mat["forecast"]["weekly"] == pytest.approx(40, abs=2)
    assert mat["opportunity"] == {"matched_trends": 1, "best_action": "TEST", "top_trend": "yoga mat revival"}
    assert mat["price"] is None  # not followed
    empty = rows["Mystery Box"]
    assert empty["market"] is None and empty["volume"] is None and empty["social"]["reach"]["rank"] is None and empty["forecast"]["state"] == "insufficient"
    assert empty["opportunity"]["matched_trends"] == 0 and empty["restock"] is None
    assert mat["ads"]["action"] in ("scale_up", "hold", "pull_back") and mat["ads"]["reasons"]  # ad spend guidance rides on every row
    assert empty["ads"] is None  # nothing known about its demand or stock


async def test_insights_with_no_products_is_an_empty_list(world, asgi_app):
    org = await world.org()
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()["products"] == []


async def test_a_phrase_with_no_searches_shows_its_closest_broader_phrase_and_its_counts_come_from_the_broader_tag(world, asgi_app, admin_conn):
    """The first production upload had four products with 0 searches a month and several with empty hashtag counts, because the
    AI's phrase was longer than anyone searches ("foldable aluminum laptop stand")."""
    org = await world.org()
    suffix = uuid.uuid4().hex[:6]
    long_phrase, short = f"foldable aluminum laptop stand {suffix}", f"laptop stand {suffix}"
    middle = f"aluminum laptop stand {suffix}"
    tag = "".join(c for c in short if c.isalnum())
    for phrase in (long_phrase, middle, short):
        world.remember(phrase)
    world.remember(tag=tag)
    long_tag = "".join(c for c in long_phrase if c.isalnum())
    world.remember(tag=long_tag)
    await world.product(org, "Laptop Stand", "Tech", long_phrase, weeks=0)
    await world.product(org, "Plain", "Home", f"plain thing {suffix}")
    world.remember(f"plain thing {suffix}")
    await admin_conn.execute("INSERT INTO keyword_search_volume (keyword, search_volume, search_volume_growth_pct) VALUES ($1, 0, NULL), ($2, 0, NULL), ($3, 5400, -3.5)", long_phrase, middle, short)
    for days_ago, posts in ((6, 20_000), (0, 21_000)):
        await admin_conn.execute("INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES ('tiktok', $1, $2, current_date - $3::int)", tag, posts, days_ago)
    # TikTok answers for any string: the long tag comes back with a handful of posts, which is not a conversation (first production run: 6 posts)
    await admin_conn.execute("INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, views_total, captured_on) VALUES ('tiktok', $1, 6, 682, current_date)", long_tag)
    token = await world.user(org, "viewer")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        body = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()

    rows = {r["name"]: r for r in body["products"]}
    stand = rows["Laptop Stand"]
    assert stand["volume"] == {"monthly": 5400, "growth_pct": -3.5, "read_as": short}  # says which phrase the number is for
    assert stand["social"]["reach"]["tiktok_posts"] == 21_000  # the broader tag's counts
    assert stand["social"]["momentum"]["growth_pct"]["tiktok"] == pytest.approx(5.86, abs=0.1)
    assert rows["Plain"]["volume"] is None  # no volume anywhere: nothing shown, not a 0


async def test_with_one_count_the_baseline_says_when_growth_can_first_be_measured(world, asgi_app, admin_conn):
    org = await world.org()
    kw = f"yoga mat {uuid.uuid4().hex[:6]}"
    tag = "".join(c for c in kw if c.isalnum())
    world.remember(kw, tag)
    await world.product(org, "Mat", "Fitness", kw)
    await admin_conn.execute("INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES ('tiktok', $1, 5000, current_date - 2)", tag)
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        body = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()
    social = body["products"][0]["social"]
    assert social["reach"]["tiktok_posts"] == 5000 and social["reach"]["rank"] is None and social["momentum"]["growth_pct"] == {}
    assert social["momentum"]["next_count_on"] == str(date.today() - timedelta(days=2) + timedelta(days=6))  # first count + 6 days


class SlowEngines(FakeEngines):
    """Every engine call takes `delay` seconds, and the number in flight at once is remembered."""

    def __init__(self, delay, **answers):
        super().__init__(**answers)
        self.delay, self.in_flight, self.peak = delay, 0, 0
        self.first_start = self.last_end = None

    async def __call__(self, engine, task, kwargs, timeout=None):
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        self.first_start = self.first_start or time.monotonic()
        try:
            await asyncio.sleep(self.delay)
            return await super().__call__(engine, task, kwargs, timeout)
        finally:
            self.in_flight -= 1
            self.last_end = time.monotonic()


async def test_the_independent_steps_run_together_so_a_run_takes_as_long_as_its_slowest_step(world, quiet, monkeypatch):
    org = await world.org()
    for i in range(3):
        await world.product(org, f"Thing {i}", "Home", f"thing number {i}")
    slow = SlowEngines(0.6)  # four engine calls: history, volume, signals, social
    monkeypatch.setattr(engines, "call_engine", slow)
    run_id = await world.new_run(org)

    await pipeline.run_pipeline(org, run_id)

    assert slow.peak == 4  # all four engine steps were waiting on their provider at the same moment
    # from the first engine call starting to the last one ending: about one delay together, 2.4 s one after another
    assert slow.last_end - slow.first_start < 1.2
    row = await world.run_row(org, run_id)
    assert row.status == "completed" and [s["status"] for s in row.steps].count("done") >= 7  # none lost an update to another finishing at once
    assert all(s["finished_at"] for s in row.steps)


async def test_steps_finishing_at_the_same_moment_do_not_overwrite_each_others_progress(world, quiet, monkeypatch):
    """The run row's steps are rewritten whole on every update, so two steps ending together could lose one's result."""
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    monkeypatch.setattr(engines, "call_engine", SlowEngines(0.05))  # all four finish within a few milliseconds of each other
    for _ in range(3):
        run_id = await world.new_run(org)
        await pipeline.run_pipeline(org, run_id)
        row = await world.run_row(org, run_id)
        assert [s["status"] for s in row.steps].count("running") == 0 and all(s["detail"] for s in row.steps if s["status"] == "done")
        assert float(row.spent_usd) == pytest.approx(sum(s["cost_usd"] for s in row.steps), abs=1e-3)


async def test_the_tag_with_the_most_posts_is_the_one_shown_whether_it_is_the_full_phrase_or_the_broad_one(world, asgi_app, admin_conn):
    org = await world.org()
    suffix = uuid.uuid4().hex[:6]
    specific = f"orthopedic dog bed {suffix}"
    broad = f"dog bed {suffix}"
    big_tag, small_tag = "".join(c for c in specific if c.isalnum()), "".join(c for c in broad if c.isalnum())
    for phrase in (specific, broad):
        world.remember(phrase)
    world.remember(tag=big_tag)
    world.remember(tag=small_tag)
    await world.product(org, "Orthopedic Bed", "Pets", specific)
    # here the full phrase is the bigger tag, so it is the one used (the broad one is not always the bigger)
    await admin_conn.execute("INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES ('instagram', $1, 5000, current_date), ('instagram', $2, 300, current_date)", big_tag, small_tag)
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        body = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()
    assert body["products"][0]["social"]["reach"]["instagram_posts"] == 5000


async def test_a_reading_is_as_of_the_day_the_videos_were_collected_and_only_the_newest_collection_counts(world, asgi_app, admin_conn):
    """The first version recomputed views a day at read time, so a pull showed nothing 14 days later."""
    org = await world.org()
    kw = f"standing desk {uuid.uuid4().hex[:6]}"
    world.remember(kw)
    await world.product(org, "Desk", "Home", kw)

    async def videos(views, collected_days_ago):
        for _ in range(3):
            await admin_conn.execute(
                "INSERT INTO staged_raw_signals (source, external_id, raw_text, query, published_at, scraped_at, metrics) VALUES "
                "('apify_tiktok', $1, 'video', $2, now() - make_interval(days => $3 + 2), now() - make_interval(days => $3), $4::jsonb)",
                f"v-{uuid.uuid4()}", kw, collected_days_ago, json.dumps({"views": views}))

    await videos(10_000_000, 23)  # an older collection, close enough in time that its videos would count if it were not set aside
    await videos(50_000, 20)  # the newest: collected 20 days ago, its videos were 2 days old then
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        reach = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()["products"][0]["social"]["reach"]
    assert reach["views_per_day"] == 25_000 and reach["videos"] == 3  # 50,000 views over 2 days, as of 20 days ago: still there, and not the old one
    assert reach["measured_on"] == str(date.today() - timedelta(days=20))


# --- limits on how many paid runs can be started ----------------------------------------------------------------------------------


async def _finish(admin_conn, run_id, spent=0.1):
    await admin_conn.execute("UPDATE onboarding_runs SET status = 'completed', spent_usd = $2, finished_at = now() WHERE id = $1", run_id, spent)


async def _create(org, **kwargs):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        run = await pipeline.create_run(db, org, "manual", **kwargs)
        run_id = run.id
        await db.commit()
    return run_id


async def test_a_client_may_start_only_so_many_runs_in_24_hours(world, admin_conn, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "onboarding_runs_per_day", 2)
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    monkeypatch.setattr(onboarding.run_onboarding_pipeline_task, "delay", lambda *a: None)
    org = await world.org()
    for _ in range(2):
        await _finish(admin_conn, await _create(org))
    with pytest.raises(pipeline.RunRefused) as refused:
        await _create(org)
    assert refused.value.reason == "client_limit" and "2 times in the last 24 hours" in refused.value.message
    token = await world.user(org, "client_manager")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        reply = await client.post("/pipeline/run", headers={"Authorization": f"Bearer {token}"})
    assert reply.status_code == 429 and "limit" in reply.json()["detail"]
    # runs older than a day do not count
    await admin_conn.execute("UPDATE onboarding_runs SET created_at = now() - interval '25 hours' WHERE organization_id = $1", org)
    await _finish(admin_conn, await _create(org))


async def test_all_clients_together_are_refused_once_the_days_budget_is_spent(world, admin_conn, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    monkeypatch.setattr(settings, "onboarding_budget_usd", 3.0)
    monkeypatch.setattr(settings, "onboarding_daily_budget_usd", 10.0)
    monkeypatch.setattr(onboarding.run_onboarding_pipeline_task, "delay", lambda *a: None)
    org, other = await world.org(), await world.org()
    spent = await admin_conn.fetchval("SELECT coalesce(sum(CASE WHEN status = 'running' THEN budget_usd ELSE spent_usd END), 0) FROM onboarding_runs WHERE created_at >= now() - interval '24 hours'")
    earlier = await _create(other)
    await _finish(admin_conn, earlier, spent=10.0 - float(spent) - 3.0 + 0.5)  # leaves 2.5 of the 10 for the day, and a run asks for 3
    with pytest.raises(pipeline.RunRefused) as refused:
        await _create(org)
    assert refused.value.reason == "platform_limit"
    token = await world.user(org, "client_manager")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.post("/pipeline/run", headers={"Authorization": f"Bearer {token}"})).status_code == 503
    await admin_conn.execute("UPDATE onboarding_runs SET spent_usd = 1 WHERE id = $1", earlier)  # room again
    await _finish(admin_conn, await _create(org))


# --- a run lost with its worker ----------------------------------------------------------------------------------------------------


def test_a_running_run_is_lost_when_it_is_old_or_has_made_no_progress_for_a_while():
    from types import SimpleNamespace

    now = datetime.now(timezone.utc)
    ago = lambda **kw: now - timedelta(**kw)  # noqa: E731
    step = lambda **kw: {"key": "k", "status": "running", **{k: v.isoformat() for k, v in kw.items()}}  # noqa: E731
    run = lambda created, steps=(), status="running": SimpleNamespace(status=status, created_at=created, steps=list(steps))  # noqa: E731
    assert not pipeline.is_stale(run(ago(minutes=2)), now)
    assert pipeline.is_stale(run(ago(hours=3), [step(finished_at=ago(minutes=1))]), now)  # too old, whatever it did
    assert pipeline.is_stale(run(ago(hours=1), [step(started_at=ago(minutes=50), finished_at=ago(minutes=40))]), now)  # silent for 40 minutes
    assert not pipeline.is_stale(run(ago(hours=1), [step(started_at=ago(minutes=50), finished_at=ago(minutes=5))]), now)  # a step finished 5 minutes ago
    assert pipeline.is_stale(run(ago(minutes=45)), now)  # never started a step
    assert not pipeline.is_stale(run(ago(hours=5), status="completed"), now)  # only a running run can be lost


async def test_a_run_that_stopped_making_progress_does_not_block_the_next_one_for_two_hours(world, admin_conn):
    org = await world.org()
    first = await _create(org)
    started = (datetime.now(timezone.utc) - timedelta(minutes=50)).isoformat()
    await admin_conn.execute(
        "UPDATE onboarding_runs SET created_at = now() - interval '1 hour', steps = $2::jsonb WHERE id = $1", first,
        json.dumps([{"key": "products", "status": "done", "started_at": started, "finished_at": started}]))
    second = await _create(org)  # the first was lost 50 minutes ago (a deploy restarted its worker): it is marked failed, not waited for
    assert second != first
    old = await world.run_row(org, first)
    assert old.status == "failed" and "interrupted" in old.error


# --- two starts at the same moment, the budget when it is small --------------------------------------------------------------------


async def test_a_start_that_loses_the_race_is_refused_cleanly_not_with_a_server_error(world, admin_conn):
    org = await world.org()
    await _create(org)  # one is running
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        rival = pipeline.OnboardingRun(organization_id=org, trigger="manual", steps=[], budget_usd=3.0)
        assert await pipeline._insert_run(db, rival) is False  # the database's one-running-per-client rule says no
        assert await db.scalar(pipeline.select(pipeline.func.count()).select_from(pipeline.OnboardingRun)) == 1  # the session still works


async def test_a_budget_smaller_than_the_steps_shares_shrinks_them_in_proportion(world, quiet, engines_ok, monkeypatch):
    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    monkeypatch.setattr(settings, "onboarding_budget_usd", 1.0)
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    caps = [engines_ok.asked("app.tasks.run_market_trend_refresh_for")[0]["max_cost_usd"], engines_ok.asked("app.tasks.collect_for_keywords")[0]["max_cost_usd"]]
    assert caps == [pytest.approx(0.75 * 1.0 / 1.7), pytest.approx(0.6 * 1.0 / 1.7)]  # 1.00 of budget against shares that add up to 1.70
    assert not engines_ok.asked("app.tasks.collect_social_for_keywords")  # nothing is left for social


async def test_a_guard_that_cannot_be_read_does_not_stop_the_analysis_and_says_so(world, monkeypatch, caplog):
    """On production the worker had no login for the cross-tenant read, the guard raised, and no upload started an analysis (silently)."""
    async def unreachable():
        raise OSError("Connect call failed ('127.0.0.1', 5432)")

    monkeypatch.setattr(pipeline, "platform_spend_last_day", unreachable)
    org = await world.org()
    run_id = await _create(org)  # the run starts; the per-client limit and the run's budget still hold
    assert run_id
    assert "could not read the platform's spend" in caplog.text


async def test_attention_against_size_reaches_the_insights_once_enough_phrases_are_tracked(world, asgi_app, admin_conn):
    org = await world.org()
    tag = uuid.uuid4().hex[:6]
    phrases = [f"topic {i} {tag}" for i in range(11)]
    for p in phrases:
        world.remember(p)
    await world.product(org, "Standout", "Home", phrases[0])
    await world.product(org, "Ordinary", "Home", phrases[5])
    for i, p in enumerate(phrases):
        searches = int(10 ** (3 + i / 4))
        await admin_conn.execute("INSERT INTO keyword_search_volume (keyword, search_volume, search_volume_growth_pct) VALUES ($1, $2, NULL)", p, searches)
        per_day = searches / 10 * (6 if i == 0 else 1)  # every phrase gets the attention its size predicts, but the first gets six times that
        for _ in range(3):
            await admin_conn.execute(
                "INSERT INTO staged_raw_signals (source, external_id, raw_text, query, published_at, scraped_at, metrics) VALUES "
                "('apify_tiktok', $1, 'video', $2, now() - interval '2 days', now(), $3::jsonb)", f"v-{uuid.uuid4()}", p, json.dumps({"views": int(per_day * 2)}))
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        products = {r["name"]: r for r in (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()["products"]}
    standout, ordinary = products["Standout"]["social"]["reach"]["vs_size"], products["Ordinary"]["social"]["reach"]["vs_size"]
    assert standout["phrases"] >= 11 and standout["times"] > 2.5  # well above what its size predicts
    assert 0.5 < ordinary["times"] < 1.5  # on the line, give or take the pull of the one standout


async def test_a_paid_step_that_times_out_is_counted_at_its_whole_allowance_and_a_plain_failure_is_not(world, quiet, engines_ok):
    from app.engines import EngineTimeout

    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")
    engines_ok.answers["app.tasks.collect_social_for_keywords"] = EngineTimeout("the ingestion engine did not answer within 1200 seconds")
    engines_ok.answers["app.tasks.run_market_trend_refresh_for"] = EngineError("the forecasting engine failed: HTTP 500")  # fails at once: nothing to count
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    row = await world.run_row(org, run_id)
    got = steps(row)
    social_cap = got["social"]["cost_usd"]
    assert got["social"]["status"] == "failed" and social_cap > 0
    assert "Counted at its full allowance" in got["social"]["detail"] and "did not answer within 1200 seconds" in got["social"]["detail"]
    assert got["history"]["status"] == "failed" and got["history"]["cost_usd"] == 0  # a failure the engine reported is not a timeout
    assert float(row.spent_usd) >= social_cap  # the run's own total and the daily guard see it


async def test_a_timeout_in_a_step_with_no_allowance_adds_no_cost(world, quiet, engines_ok, monkeypatch):
    from app.engines import EngineTimeout

    org = await world.org()
    await world.product(org, "Yoga Mat", "Fitness", "yoga mat")

    async def slow_forecast(ctx):
        raise EngineTimeout("the forecasting engine did not answer within 1200 seconds")

    monkeypatch.setitem(pipeline.HANDLERS, "forecast", slow_forecast)  # a step that has no paid allowance
    run_id = await world.new_run(org)
    await pipeline.run_pipeline(org, run_id)
    forecast = steps(await world.run_row(org, run_id))["forecast"]
    assert forecast["status"] == "failed" and forecast["cost_usd"] == 0 and "Counted at" not in forecast["detail"]


async def test_the_insights_do_not_run_a_query_per_product_for_price_tracking(world, admin_conn):
    """The page ran 70 statements for 15 products on production, 45 of them on product_price_tracking (a lookup and a count per product)."""
    from sqlalchemy import event

    from app.insights import build_insights
    from app.models import Organization

    tag = uuid.uuid4().hex[:6]

    async def statements(n_products):
        org = await world.org()
        for i in range(n_products):
            phrase = f"track thing {i} {tag}-{n_products}"
            world.remember(phrase)
            pid = await world.product(org, f"Thing {i}", "Home", phrase)
            await admin_conn.execute(
                "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')", pid, org, phrase)
        seen = []
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            engine = db.get_bind()
            engine = getattr(engine, "sync_engine", engine)
            listener = lambda conn, cur, stmt, params, ctx, many: seen.append(stmt)  # noqa: E731
            event.listen(engine, "before_cursor_execute", listener)
            try:
                rows = await build_insights(db, await db.get(Organization, org))
            finally:
                event.remove(engine, "before_cursor_execute", listener)
        assert len(rows) == n_products and all(r["price"] is not None for r in rows)
        return seen

    few, many = await statements(3), await statements(9)
    assert sum("product_price_tracking" in s for s in many) <= 3  # read once (plus the one count), however many products
    # what still grows is the reading lookup per tracked product (two statements when there is no reading yet): six more products, at most 12 more
    assert len(many) - len(few) <= 12


# --- the seasonal outlook ---------------------------------------------------------------------------------------------------------


async def _outlook(admin_conn, keyword, signal, last_year=None, two_years=None, as_of=date(2026, 8, 1), note=None):
    await admin_conn.execute(
        "INSERT INTO keyword_seasonal_outlook (keyword, signal, as_of, searches_3m, last_year_pct, two_years_ago_pct, months_of_history, note) VALUES ($1, $2, $3, 900, $4, $5, 94, $6)",
        keyword, signal, as_of, last_year, two_years, note)  # the engine dates a read it could not make as well: only `signal` says so


async def test_the_seasonal_read_reaches_the_insights_with_the_stretch_named_and_the_change_that_held_in_both_years(world, asgi_app, admin_conn):
    org = await world.org()
    s = uuid.uuid4().hex[:6]
    ramp, dip, flat, small, unread = (f"{w} {s}" for w in ("ramp", "dip", "flat", "small", "unread"))
    for kw in (ramp, dip, flat, small, unread):
        world.remember(kw)
        await world.product(org, kw.title(), "Home", kw)
    await _outlook(admin_conn, ramp, "ramp", 120.5, 95.0)
    await _outlook(admin_conn, dip, "dip", -60.0, -40.0)
    await _outlook(admin_conn, flat, "none", 5.0, -10.0)
    await _outlook(admin_conn, small, "insufficient", note="under 100 searches a month")
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        body = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()
    rows = {r["keyword"]: r["seasonal"] for r in body["products"]}
    assert rows[ramp] == {"signal": "ramp", "as_of": "2026-08", "stretch": "Sep–Nov", "versus": "Jun–Aug", "last_year_pct": 120.5, "two_years_ago_pct": 95.0, "both_years_pct": 95.0, "read_as": None}
    assert rows[dip]["signal"] == "dip" and rows[dip]["both_years_pct"] == -40.0  # the smaller fall: it fell at least this much in each year
    assert rows[flat]["signal"] == "none" and rows[flat]["both_years_pct"] is None
    assert rows[small] is None and rows[unread] is None  # could not be read, or never looked up: nothing shown, never invented


async def test_a_phrase_that_could_not_be_read_shows_the_seasonal_read_of_its_closest_broader_phrase_and_says_which(world, asgi_app, admin_conn):
    org = await world.org()
    s = uuid.uuid4().hex[:6]
    long_phrase, middle, short = f"foldable aluminum laptop stand {s}", f"aluminum laptop stand {s}", f"laptop stand {s}"
    for phrase in (long_phrase, middle, short):
        world.remember(phrase)
    await world.product(org, "Laptop Stand", "Tech", long_phrase)
    await _outlook(admin_conn, long_phrase, "insufficient", note="under 100 searches a month")
    await _outlook(admin_conn, short, "ramp", 80.0, 70.0)
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        body = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()
    seasonal = body["products"][0]["seasonal"]
    assert seasonal["signal"] == "ramp" and seasonal["read_as"] == short and seasonal["both_years_pct"] == 70.0


async def test_a_phrase_with_its_own_no_pattern_read_is_not_overridden_by_a_broader_phrase_that_has_one(world, asgi_app, admin_conn):
    org = await world.org()
    s = uuid.uuid4().hex[:6]
    long_phrase, short = f"foldable aluminum laptop stand {s}", f"laptop stand {s}"
    for phrase in (long_phrase, short):
        world.remember(phrase)
    await world.product(org, "Laptop Stand", "Tech", long_phrase)
    await _outlook(admin_conn, long_phrase, "none", 3.0, 8.0)
    await _outlook(admin_conn, short, "ramp", 80.0, 70.0)
    token = await world.user(org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        seasonal = (await client.get("/pipeline/insights", headers={"Authorization": f"Bearer {token}"})).json()["products"][0]["seasonal"]
    assert seasonal["signal"] == "none" and seasonal["read_as"] is None


def test_the_stretch_names_wrap_around_the_new_year():
    from app.insights import _stretch

    assert _stretch(date(2026, 8, 1)) == ("Sep–Nov", "Jun–Aug")
    assert _stretch(date(2026, 11, 1)) == ("Dec–Feb", "Sep–Nov")
    assert _stretch(date(2026, 1, 1)) == ("Feb–Apr", "Nov–Jan")
    assert _stretch(date(2026, 12, 1)) == ("Jan–Mar", "Oct–Dec")
