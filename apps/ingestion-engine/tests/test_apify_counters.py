"""Weekly hashtag counters against a mocked Apify API (httpx.MockTransport): no network, no token, no
spend. Field shapes are the real ones seen in the 2026-10-04 probe (docs/APIFY_PROBE_2026-10.md)."""

import asyncio
import itertools
import json
import os
import uuid
from datetime import date

import asyncpg
import httpx
import pytest

from app import db, tasks
from app.config import settings
from app.connectors import apify_counters as mod

TODAY = date(2026, 10, 6)
TRENDING = [
    {"hashtagId": "220389", "hashtag": "reggie", "country": "US", "periodDays": 7, "industryId": None, "rank": 1, "posts": 79067,
     "views": 890542254, "momentum": 47.44, "trendStage": "rising", "volatility": 28.44,
     "popularityCurve": [{"timestamp": "2026-09-27T00:00:00.000Z", "value": 0}, {"timestamp": "2026-09-28T00:00:00.000Z", "value": 62.2}]},
    {"hashtagId": "9376388", "hashtag": "mandiri", "country": "US", "periodDays": 7, "industryId": "10000000000", "rank": 2, "posts": 4364,
     "views": 45362441, "momentum": -15.18, "trendStage": "fading", "volatility": 34.16, "popularityCurve": "not a list"},
]


class FakeApify:
    def __init__(self):
        self.run_ids = itertools.count()
        self.runs = {}  # run id -> (actor, input)
        self.starts = []  # (actor, params, input)
        self.failed_actors = set()
        self.tiktok_missing = set()
        self.instagram_stubs = False  # how the old Actor failed from 2026-12-07: every tag, a count of 0
        self.monthly_usage = 1.0

    def _items(self, actor, run_input):
        if actor.startswith("instagram-data-api~instagram-hashtag-stats"):
            if self.instagram_stubs:
                return [{"hashtag": h, "postsCount": 0, "type": "hashtag"} for h in run_input["hashtags"]]
            return [{"hashtag": h, "postsCount": 100_500 + i, "postsCountText": "100,5 тис.", "relatedHashtags": [{"hashtag": "cricket", "posts": 45250000}, "junk"]}
                    for i, h in enumerate(run_input["hashtags"])]
        if actor.startswith("parseforge"):
            tags = [h for h in run_input["hashtags"] if h not in self.tiktok_missing]
            return [{"hashtagName": h, "publishCountAllTime": 1000 + i, "videoViewsAllTime": 5_000_000 + i} for i, h in enumerate(tags)]
        return TRENDING

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.headers.get("authorization") == "Bearer test-token"
        if request.method == "POST" and path.endswith("/runs"):
            actor = path.split("/acts/")[1].split("/")[0]
            assert "/" not in actor and "~" in actor, actor
            run_input = json.loads(request.content)
            self.starts.append((actor, dict(request.url.params), run_input))
            rid = f"r{next(self.run_ids)}"
            self.runs[rid] = (actor, run_input)
            return httpx.Response(201, json={"data": {"id": rid, "status": "READY", "defaultDatasetId": f"ds-{rid}"}})
        if path.startswith("/v2/actor-runs/"):
            rid = path.rsplit("/", 1)[1]
            actor = self.runs[rid][0]
            status, msg = ("FAILED", "Actor crashed") if actor in self.failed_actors else ("SUCCEEDED", "ok")
            return httpx.Response(200, json={"data": {"id": rid, "status": status, "statusMessage": msg, "defaultDatasetId": f"ds-{rid}", "usageTotalUsd": 0.02}})
        if path == "/v2/users/me/usage/monthly":
            return httpx.Response(200, json={"data": {"totalUsageCreditsUsdAfterVolumeDiscount": self.monthly_usage}})
        if path.startswith("/v2/datasets/"):
            return httpx.Response(200, json=self._items(*self.runs[path.split("/")[3][3:]]))
        raise AssertionError(f"unexpected {request.method} {path}")


@pytest.fixture
def fake(monkeypatch):
    api = FakeApify()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(api), **kw))
    monkeypatch.setattr(mod, "COST_SETTLE_SECONDS", 0)
    monkeypatch.setattr(settings, "apify_api_token", "test-token")
    monkeypatch.setattr(settings, "apify_max_charge_usd_per_run", 0.5)
    monkeypatch.setattr(settings, "apify_monthly_budget_usd", 45.0)
    monkeypatch.setattr(settings, "social_counters_trending", True)
    monkeypatch.setattr(settings, "social_counters_instagram", True)  # off in production since 2026-12-08; its own test turns it off
    return api


def _collect(hashtags):
    return asyncio.run(mod.collect(hashtags, today=TODAY))


def test_a_tag_is_the_keyword_without_spaces_or_symbols():
    assert mod.hashtag_for("Dog Bed") == "dogbed"
    assert mod.hashtag_for("usb-c cable (6ft)") == "usbccable6ft"
    assert mod.hashtag_for("ab") is None and mod.hashtag_for("!!!") is None and mod.hashtag_for("x" * 41) is None
    assert mod.hashtag_for("Büro Stuhl") == "bürostuhl" and mod.hashtag_for("办公椅") == "办公椅"  # letters of any language stay (the API's rule)


def test_counts_in_every_shape_the_actors_send():
    assert [mod._count(v) for v in ("587.36 K", "45.25 m", "1.2 B", "1,234", 5, 5.0, "—", "", None, True, -1)] == [
        587360, 45250000, 1200000000, 1234, 5, 5, None, None, None, None, None]


def test_instagram_rows_take_the_exact_count_never_the_localized_text():
    row = mod.parse_instagram({"hashtag": "DogBed", "postsCount": 932950, "postsCountText": "932 Tsd.",
                               "relatedHashtags": [{"hashtag": "dogbeds", "posts": 210544}, {"hashtag": "#icc", "posts": None}, "junk"]})
    assert (row["hashtag"], row["posts_total"], row["views_total"]) == ("dogbed", 932950, None)
    assert row["related"] == [{"hashtag": "dogbeds", "posts": 210544}, {"hashtag": "icc", "posts": None}]
    assert mod.parse_instagram({"hashtag": "x", "postsCount": None}) is None  # a tag Instagram does not know: no row
    assert mod.parse_instagram({"hashtag": "x", "postsCount": 0}) is None  # 0 is how the old Actor failed: no row


def test_tiktok_and_trending_rows():
    assert mod.parse_tiktok({"hashtagName": "dogbed", "publishCountAllTime": 173406, "videoViewsAllTime": 1762813589}) == {
        "platform": "tiktok", "hashtag": "dogbed", "posts_total": 173406, "views_total": 1762813589, "related": None}
    overall, sliced = (mod.parse_trending(i) for i in TRENDING)
    assert (overall["industry_id"], overall["rank"], overall["trend_stage"], overall["momentum"]) == ("", 1, "rising", 47.44)
    assert len(overall["curve"]) == 2 and sliced["curve"] is None and sliced["industry_id"] == "10000000000"


def test_full_snapshot_is_chunked_capped_and_costed(fake):
    tags = [f"tag{i:02d}" for i in range(10)]
    fake.tiktok_missing = {"tag03"}
    result = _collect(tags)

    actors = [s[0] for s in fake.starts]
    assert actors.count("instagram-data-api~instagram-hashtag-stats") == 1  # one run for up to 50 hashtags
    ig_input = next(s[2] for s in fake.starts if s[0].startswith("instagram-data-api"))
    assert not ig_input["includeTopPosts"] and not ig_input["includeLatestPosts"]  # counts only: posts cost extra
    assert actors.count("parseforge~tiktok-hashtag-analytics-scraper") == 2  # 8 + 2: inside the run time limit
    assert actors.count("webdata_labs~tiktok-hashtag-trends-scraper") == 1
    for _, params, _ in fake.starts:  # Apify enforces the dollar cap and the item cap on every run
        assert float(params["maxTotalChargeUsd"]) == 0.5 and int(params["maxItems"]) >= 1
    tiktok_inputs = [s[2] for s in fake.starts if s[0].startswith("parseforge")]
    assert [len(i["hashtags"]) for i in tiktok_inputs] == [8, 2] and all(i["period"] == 7 for i in tiktok_inputs)

    ig = [r for r in result.counters if r["platform"] == "instagram"]
    tt = [r for r in result.counters if r["platform"] == "tiktok"]
    assert len(ig) == 10 and ig[0]["posts_total"] == 100_500 and ig[0]["related"] == [{"hashtag": "cricket", "posts": 45250000}]
    assert len(tt) == 9 and "tag03" not in {r["hashtag"] for r in tt}
    assert all(r["captured_on"] == TODAY and r["collector_run_id"] for r in result.counters)
    assert result.failed == ["tiktok: 1 of 10 hashtags returned no counts"]  # not lost silently
    assert [(r["industry_id"], r["hashtag"]) for r in result.trending] == [("", "reggie"), ("10000000000", "mandiri")]
    assert result.cost_usd == pytest.approx(0.02 * 4) and result.monthly_usage_usd == 1.0


def test_a_platform_that_counts_none_of_the_hashtags_is_broken_not_a_few_missing(fake):
    fake.instagram_stubs = True
    result = _collect([f"tag{i:02d}" for i in range(10)])
    assert not [r for r in result.counters if r["platform"] == "instagram"]
    assert len([r for r in result.counters if r["platform"] == "tiktok"]) == 10  # TikTok still counted
    assert result.broken == ["instagram: none of the 10 hashtags came back with a post count; the Actor's output may have changed"]
    assert not any(f.startswith("instagram") for f in result.failed)


def test_instagram_switched_off_starts_no_instagram_run_and_tiktok_still_counts(fake, monkeypatch):
    monkeypatch.setattr(settings, "social_counters_instagram", False)
    result = _collect([f"tag{i:02d}" for i in range(10)])
    assert not any(s[0].startswith("instagram-data-api") for s in fake.starts)
    assert len(result.counters) == 10 and {r["platform"] for r in result.counters} == {"tiktok"}
    assert not result.broken and not any(f.startswith("instagram") for f in result.failed)


def test_the_task_does_nothing_where_instagram_is_off_and_there_is_no_tiktok(monkeypatch):
    import dataclasses
    from app import config
    _task_env(monkeypatch, social_counters_instagram=False)
    monkeypatch.setattr(config, "MARKET", dataclasses.replace(config.MARKET, tiktok=False))  # India
    async def must_not_run(hashtags, include_trending=None):
        raise AssertionError("nothing should be collected")
    monkeypatch.setattr(mod, "collect", must_not_run)
    assert asyncio.run(tasks._run_social_counters()) == {"skipped_disabled": True}


def test_one_failed_run_keeps_its_partial_data_and_does_not_stop_the_others(fake):
    fake.failed_actors = {"parseforge~tiktok-hashtag-analytics-scraper"}
    result = _collect(["tag01", "tag02"])
    assert len([r for r in result.counters if r["platform"] == "instagram"]) == 2  # Instagram unaffected
    assert len([r for r in result.counters if r["platform"] == "tiktok"]) == 2  # a failed run's dataset was already billed: read it
    assert result.failed == ["tiktok: run FAILED: Actor crashed"] and len(result.trending) == 2


def test_the_trending_run_is_optional(fake, monkeypatch):
    monkeypatch.setattr(settings, "social_counters_trending", False)
    result = _collect(["tag01"])
    assert not any(s[0].startswith("webdata") for s in fake.starts) and result.trending == []


def test_nothing_starts_once_the_monthly_budget_is_used(fake):
    fake.monthly_usage = 45.0
    with pytest.raises(mod.ApifyBudgetReached, match=r"\$45\.00 used this month of \$45\.00"):
        _collect(["tag01"])
    assert fake.starts == []  # no run, so no spend


def test_the_tag_list_puts_the_clients_keywords_first_and_is_capped(monkeypatch):
    monkeypatch.setattr(mod, "counter_keywords", lambda: ["Dog Bed", "dog  bed", "cricket bat", "ab", "yoga mat"])
    monkeypatch.setattr(settings, "social_counters_max_hashtags", 2)
    assert mod.counter_hashtags() == ["dogbed", "cricketbat"]  # de-duplicated, too-short tags dropped, then capped


def _task_env(monkeypatch, **overrides):
    async def no_refresh():
        return []

    async def never_counted(hashtags):
        return {}

    async def none_known(hashtags):
        return {}

    monkeypatch.setattr(tasks, "refresh_client_keywords", no_refresh)
    monkeypatch.setattr(tasks, "latest_counter_dates", never_counted)
    monkeypatch.setattr(tasks, "hashtag_sizes", none_known)
    monkeypatch.setattr(settings, "social_counters_enabled", True)
    monkeypatch.setattr(settings, "apify_api_token", "test-token")
    for k, v in overrides.items():
        monkeypatch.setattr(settings, k, v)


def test_the_task_is_off_by_default_and_reports_a_missing_token(monkeypatch):
    monkeypatch.setattr(settings, "social_counters_enabled", False)
    assert asyncio.run(tasks._run_social_counters()) == {"skipped_disabled": True}
    _task_env(monkeypatch, apify_api_token="")
    result = asyncio.run(tasks._run_social_counters())
    assert result["skipped_disabled"] and "apify_api_token" in result["reason"]  # shows as a failed run in Monitoring


def test_the_task_inserts_both_tables_and_reports_the_cost(monkeypatch):
    _task_env(monkeypatch)
    monkeypatch.setattr(mod, "counter_keywords", lambda: ["dog bed"])
    seen = {}

    async def fake_collect(hashtags, include_trending=None):
        seen["tags"] = hashtags
        return mod.CounterResult(counters=[{"platform": "tiktok"}], trending=[{"hashtag": "a"}, {"hashtag": "b"}], failed=["x"], cost_usd=0.12, monthly_usage_usd=2.0)

    async def insert_counters(rows):
        return len(rows)

    async def insert_trending(rows):
        return len(rows)

    monkeypatch.setattr(mod, "collect", fake_collect)
    monkeypatch.setattr(tasks, "insert_social_counters", insert_counters)
    monkeypatch.setattr(tasks, "insert_trending_hashtags", insert_trending)
    result = asyncio.run(tasks._run_social_counters())
    assert seen["tags"] == ["dogbed"]
    assert result == {"hashtags": 1, "due": 1, "inserted_counters": 1, "inserted_trending": 2, "failed": ["x"], "cost_usd": 0.12, "monthly_usage_usd": 2.0}


def test_a_budget_stop_is_recorded_as_a_failed_run_not_hidden(monkeypatch):
    _task_env(monkeypatch)
    monkeypatch.setattr(mod, "counter_keywords", lambda: ["dog bed"])

    async def over_budget(hashtags, include_trending=None):
        raise mod.ApifyBudgetReached("Apify budget reached: $46.00 used this month of $45.00")

    monkeypatch.setattr(mod, "collect", over_budget)
    result = asyncio.run(tasks._run_social_counters())
    assert result["skipped_disabled"] and "budget reached" in result["reason"]


ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


@pytest.mark.skipif(not ADMIN_DSN, reason="TEST_ADMIN_DATABASE_URL not set — DB test skipped")
def test_snapshots_are_idempotent_per_day_and_the_series_grows_one_row_a_week():
    for url in (settings.database_url, ADMIN_DSN):
        assert url.rsplit("/", 1)[-1].split("?", 1)[0].endswith(("_ci", "_test")), "use a throwaway *_ci database"
    tag = f"zz{uuid.uuid4().hex[:8]}"

    def counter(day, posts):
        return {"platform": "instagram", "hashtag": tag, "posts_total": posts, "views_total": None, "related": [{"hashtag": "x", "posts": 1}],
                "captured_on": day, "collector_run_id": "r1"}

    def trending(day):
        return {"country": "US", "period_days": 7, "industry_id": "", "rank": 1, "hashtag": tag, "hashtag_id": "1", "posts": 5, "views": 9,
                "momentum": 12.5, "trend_stage": "rising", "volatility": 3.0, "curve": [{"timestamp": "t", "value": 1}],
                "captured_on": day, "collector_run_id": "r1"}

    async def cleanup():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await conn.execute("DELETE FROM social_hashtag_counters WHERE hashtag = $1", tag)
            await conn.execute("DELETE FROM tiktok_trending_hashtags WHERE hashtag = $1", tag)
        finally:
            await conn.close()

    try:
        assert asyncio.run(db.insert_social_counters([counter(TODAY, 1000)])) == 1
        assert asyncio.run(db.insert_social_counters([counter(TODAY, 1000)])) == 0  # a retry the same day adds nothing
        assert asyncio.run(db.insert_social_counters([counter(date(2026, 10, 13), 1450)])) == 1  # next week: a new point
        assert asyncio.run(db.insert_trending_hashtags([trending(TODAY)])) == 1
        assert asyncio.run(db.insert_trending_hashtags([trending(TODAY)])) == 0
    finally:
        asyncio.run(cleanup())


@pytest.mark.skipif(not ADMIN_DSN, reason="needs TEST_ADMIN_DATABASE_URL")
def test_a_tag_stays_due_while_a_platform_that_counted_it_before_came_back_empty():
    tag, only_tiktok = f"zz{uuid.uuid4().hex[:8]}", f"zz{uuid.uuid4().hex[:8]}"

    def counter(hashtag, platform, day):
        return {"platform": platform, "hashtag": hashtag, "posts_total": 10, "views_total": None, "related": None, "captured_on": day,
                "collector_run_id": "r1"}

    async def cleanup():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await conn.execute("DELETE FROM social_hashtag_counters WHERE hashtag = ANY($1)", [tag, only_tiktok])
        finally:
            await conn.close()

    try:
        asyncio.run(db.insert_social_counters([
            counter(tag, "instagram", date(2026, 10, 8)), counter(tag, "tiktok", date(2026, 10, 8)),
            counter(tag, "tiktok", date(2026, 10, 14)),  # Instagram came back empty on the 14th
            counter(only_tiktok, "tiktok", date(2026, 10, 14)),  # Instagram never had it: no reason to keep asking
        ]))
        assert asyncio.run(db.latest_counter_dates([tag, only_tiktok])) == {tag: date(2026, 10, 8), only_tiktok: date(2026, 10, 14)}
    finally:
        asyncio.run(cleanup())


# --- which hashtags are counted, and when ---------------------------------------------------------------------------


def test_a_long_phrase_is_counted_under_its_own_tag_and_its_broadest_and_the_bigger_count_wins():
    assert mod.hashtag_candidates("foldable aluminum laptop stand") == ["foldablealuminumlaptopstand", "aluminumlaptopstand", "laptopstand"]
    assert mod.count_candidates("foldable aluminum laptop stand") == ["foldablealuminumlaptopstand", "laptopstand"]  # not the one in between
    assert mod.count_candidates("dog bed") == ["dogbed"] and mod.count_candidates("sleeping bag and pad") == ["sleepingbagandpad"]
    assert mod.count_candidates("ab") == []
    # nothing counted yet: the most specific; after the counts: the one with the most posts, on a tie the most specific
    assert mod.tag_for("foldable aluminum laptop stand") == "foldablealuminumlaptopstand"
    assert mod.tag_for("foldable aluminum laptop stand", {"foldablealuminumlaptopstand": 6, "laptopstand": 123_716}) == "laptopstand"
    assert mod.tag_for("orthopedic dog bed", {"orthopedicdogbed": 5_000, "dogbed": 887_230}) == "dogbed"
    assert mod.tag_for("pour over coffee dripper", {"unrelatedtag": 99}) == "pourovercoffeedripper"  # a tag that is not a candidate is ignored
    assert mod.tag_for("cat scratcher lounge", {"catscratcherlounge": 240, "scratcherlounge": 240}) == "catscratcherlounge"  # a tie keeps the specific one
    assert mod.tag_for("cat scratcher lounge", {"catscratcherlounge": 240, "scratcherlounge": 900}) == "scratcherlounge"


class _Day:
    """A fixed 'now' for the task: Tuesday 2026-10-06 or Wednesday 2026-10-07, 04:00 UTC."""

    def __init__(self, day):
        self.day = day

    def now(self, tz=None):
        from datetime import datetime as real

        return real(2026, 10, self.day, 4, 0, tzinfo=tz)


def _job(monkeypatch, last, day):
    from datetime import date

    _task_env(monkeypatch)
    monkeypatch.setattr(mod, "counter_keywords", lambda: ["dog bed", "cricket bat", "yoga mat"])
    monkeypatch.setattr(tasks, "datetime", _Day(day))
    seen = {}

    async def dates(hashtags):
        return {k: date(2026, 10, d) for k, d in last.items()}

    async def fake_collect(hashtags, include_trending=None):
        seen["tags"], seen["trending"] = hashtags, include_trending
        return mod.CounterResult(counters=[], trending=[], failed=[], cost_usd=0.0, monthly_usage_usd=1.0)

    async def insert(rows):
        return len(rows)

    monkeypatch.setattr(tasks, "latest_counter_dates", dates)
    monkeypatch.setattr(mod, "collect", fake_collect)
    monkeypatch.setattr(tasks, "insert_social_counters", insert)
    monkeypatch.setattr(tasks, "insert_trending_hashtags", insert)
    return seen


def test_the_daily_job_counts_only_the_hashtags_that_are_due(monkeypatch):
    # dog bed counted 6 days ago (due), cricket bat 3 days ago (not yet), yoga mat never (due); a Wednesday: no trending feed
    seen = _job(monkeypatch, {"dogbed": 1, "cricketbat": 4}, day=7)
    result = asyncio.run(tasks._run_social_counters())
    assert seen["tags"] == ["dogbed", "yogamat"] and seen["trending"] is False
    assert result["hashtags"] == 3 and result["due"] == 2


def test_the_trending_feed_is_taken_on_tuesdays_only_and_nothing_due_means_no_run(monkeypatch):
    seen = _job(monkeypatch, {"dogbed": 5, "cricketbat": 5, "yogamat": 5}, day=7)
    assert asyncio.run(tasks._run_social_counters()) == {"hashtags": 3, "due": 0} and seen == {}  # no Apify run at all
    seen = _job(monkeypatch, {"dogbed": 5, "cricketbat": 5, "yogamat": 5}, day=6)
    result = asyncio.run(tasks._run_social_counters())
    assert seen["tags"] == [] and seen["trending"] is True and result["due"] == 0  # Tuesday: the feed alone


@pytest.mark.skipif(not ADMIN_DSN, reason="TEST_ADMIN_DATABASE_URL not set — DB test skipped")
def test_the_size_of_a_tag_is_its_newest_count_on_the_platform_where_it_is_biggest():
    import asyncpg
    from datetime import date, timedelta

    from app import db as database

    tags = ["zzlongtag", "zzrealtag", "zzemptytag", "zzgrowingtag"]

    async def run():
        admin = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await admin.execute("DELETE FROM social_hashtag_counters WHERE hashtag = ANY($1)", tags)
            today = date.today()
            await admin.execute(
                "INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES "
                "('tiktok', 'zzlongtag', 6, $1), ('instagram', 'zzlongtag', 150, $1), ('tiktok', 'zzrealtag', 123716, $1), "
                "('instagram', 'zzemptytag', NULL, $1), ('tiktok', 'zzgrowingtag', 100, $2), ('tiktok', 'zzgrowingtag', 120, $1)",
                today, today - timedelta(days=7),
            )
            return await database.hashtag_sizes(tags)
        finally:
            await admin.execute("DELETE FROM social_hashtag_counters WHERE hashtag = ANY($1)", tags)
            await admin.close()

    # the biggest platform, the newest count, and a tag that never answered is absent
    assert asyncio.run(run()) == {"zzlongtag": 150, "zzrealtag": 123716, "zzgrowingtag": 120}


def test_chart_product_phrases_are_counted_after_the_clients_keywords_and_before_the_fixed_sets(monkeypatch):
    from app import query_sets

    monkeypatch.setattr(query_sets, "_client_keywords", ["dog bed"])
    monkeypatch.setattr(query_sets, "_market_keywords", ["velvet hangers", "dog bed"])
    keywords = query_sets.counter_keywords()
    assert keywords[:2] == ["dog bed", "velvet hangers"] and keywords.count("dog bed") == 1
    assert "velvet hangers" not in query_sets.active_keywords()  # counted only: not searched by the other collectors
    assert mod.counter_hashtags()[:2] == ["dogbed", "velvethangers"]
