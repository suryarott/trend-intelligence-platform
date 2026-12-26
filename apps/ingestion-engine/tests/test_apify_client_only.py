"""The paid social pull searches only what the clients sell (not the fixed category lists), refuses to start once the month's Apify budget is reached, and can be run on demand for a client's new
products. Mocked Apify (httpx.MockTransport): no network, no token, no spend."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import app.tasks as tasks
from app import query_sets
from app.config import settings
from app.connectors import apify_social as mod
from test_apify_social import DATASETS, FakeApify

RECENT = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def apify(monkeypatch):
    api = FakeApify()
    state = {"usage": 1.0}
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/users/me/usage/monthly":
            return httpx.Response(200, json={"data": {"totalUsageCreditsUsdAfterVolumeDiscount": state["usage"]}})
        return api(request)

    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))

    async def always(*a, **k):
        return True

    monkeypatch.setattr(mod, "try_reserve", always)
    monkeypatch.setattr(mod, "COST_SETTLE_SECONDS", 0)
    monkeypatch.setattr(settings, "apify_connector_enabled", True)
    monkeypatch.setattr(settings, "apify_api_token", "test-token")
    monkeypatch.setattr(settings, "apify_max_items_per_platform", 10)
    monkeypatch.setattr(settings, "apify_monthly_budget_usd", 18.0)
    monkeypatch.setattr(settings, "apify_platforms", "instagram,tiktok,youtube")
    monkeypatch.setattr(settings, "ingestion_query_categories", "footwear,outdoor")
    monkeypatch.setattr(settings, "apify_client_keywords_only", True)
    query_sets.set_client_keywords(["dog bed", "cricket bat"])
    yield api, state
    query_sets.set_client_keywords([])


# --- what is searched ---------------------------------------------------------------------------------------------


def test_only_the_clients_products_are_searched(apify):
    api, _ = apify
    connector = mod.ApifySocialConnector()
    assert [p.key for p in connector.platforms] == ["instagram", "tiktok", "youtube"]
    asyncio.run(connector.fetch_all())
    runs = {actor: run_input for actor, _, run_input in api.starts}
    assert runs["apify~instagram-hashtag-scraper"]["hashtags"] == ["dogbed", "cricketbat"]
    assert runs["clockworks~tiktok-scraper"]["searchQueries"] == ["dog bed", "cricket bat"]
    assert runs["streamers~youtube-scraper"]["searchQueries"] == ["dog bed", "cricket bat"]


def test_the_old_behaviour_is_still_there_when_switched_back(apify, monkeypatch):
    api, _ = apify
    monkeypatch.setattr(settings, "apify_client_keywords_only", False)
    connector = mod.ApifySocialConnector()
    asyncio.run(connector.fetch_all())
    searched = next(i for a, _, i in api.starts if a == "clockworks~tiktok-scraper")["searchQueries"]
    assert searched[:2] == ["dog bed", "cricket bat"]  # the clients' words first
    # then words from the fixed lists. Which ones depends on the date (the connector rotates through them day by day), so the test
    # asks for "some, and only ones from the lists" instead of naming four that are in the window on only some days (it failed on 2026-10-08)
    fixed = [k for k in searched if k not in ("dog bed", "cricket bat")]
    assert fixed and set(fixed) <= set(query_sets.active_keywords())


def test_with_no_client_products_the_daily_task_skips_quietly_and_spends_nothing(apify):
    api, _ = apify
    query_sets.set_client_keywords([])
    assert asyncio.run(tasks._run_apify_social()) == {"skipped_disabled": True}  # no reason: not a failure, no Monitoring row
    assert api.starts == []


# --- the monthly budget ---------------------------------------------------------------------------------------------


def test_nothing_is_started_once_the_months_budget_is_reached(apify):
    api, state = apify
    state["usage"] = 18.2
    with pytest.raises(mod.ApifyBudgetReached, match=r"\$18.20 used this month of \$18.00"):
        asyncio.run(mod.ApifySocialConnector().fetch_all())
    assert api.starts == []


def test_the_daily_task_reports_a_reached_budget_as_a_reason_and_starts_nothing(apify, monkeypatch):
    api, state = apify
    state["usage"] = 18.0

    async def everything_on(names):
        return set(names)

    async def keep_clients(*a, **k):
        return None

    monkeypatch.setattr(mod, "enabled_in_admin", everything_on)
    monkeypatch.setattr(tasks, "refresh_client_keywords", keep_clients)  # the task re-reads the database's list; keep the test's
    out = asyncio.run(tasks._run_apify_social())
    assert out["skipped_disabled"] is True and "Apify budget reached" in out["reason"]  # a reason shows as a failed run in Monitoring
    assert api.starts == []


def test_spend_under_the_budget_runs_normally(apify):
    _, state = apify
    state["usage"] = 17.99
    results = asyncio.run(mod.ApifySocialConnector().fetch_all())
    assert set(results) == {"apify_instagram", "apify_tiktok", "apify_youtube"}


# --- an on-demand pull for a client's new products --------------------------------------------------------------


def test_an_on_demand_pull_runs_once_per_phrase_and_platform_and_keeps_the_view_counts(apify):
    api, _ = apify
    connector = mod.ApifySocialConnector()
    results = asyncio.run(connector.fetch_for_keywords(["dog bed", "cat toys"], ["tiktok", "youtube"], 15, max_cost_usd=5.0))
    tiktok = [i for a, _, i in api.starts if a == "clockworks~tiktok-scraper"]
    assert [i["searchQueries"] for i in tiktok] == [["dog bed"], ["cat toys"]]  # one phrase per run: several in one under-deliver
    assert all(i["resultsPerPage"] == 15 for i in tiktok)
    signal = next(s for s in results["apify_tiktok"].signals if s["external_id"] == "apify_tiktok-tt1")
    assert signal["metrics"]["views"] == 999999 and signal["metrics"]["shares"] == 5  # what a virality score reads
    assert set(results) == {"apify_tiktok", "apify_youtube"}
    assert not any("instagram" in a for a, _, _ in api.starts)  # only the platforms asked for


def test_an_on_demand_pull_stops_when_its_own_budget_is_spent(apify, monkeypatch):
    api, _ = apify
    monkeypatch.setattr(settings, "apify_max_concurrent_runs", 1)  # one phrase at a time, so the budget is checked after each
    results = asyncio.run(mod.ApifySocialConnector().fetch_for_keywords(["dog bed", "cat toys", "yoga mat"], ["tiktok"], 15, max_cost_usd=0.0001))
    assert len([1 for a, _, _ in api.starts if a == "clockworks~tiktok-scraper"]) == 1  # the first phrase ran; the rest did not
    assert any("stopped at" in note for note in results["apify_tiktok"].failed)


def test_an_on_demand_pull_also_refuses_when_the_months_budget_is_reached(apify):
    api, state = apify
    state["usage"] = 19.0
    with pytest.raises(mod.ApifyBudgetReached):
        asyncio.run(mod.ApifySocialConnector().fetch_for_keywords(["dog bed"], ["tiktok"], 15, max_cost_usd=5.0))
    assert api.starts == []


# --- the two on-demand tasks apps/api calls --------------------------------------------------------------------------


def test_phrases_from_another_service_are_cleaned():
    assert tasks._clean_keywords(["  Dog   Bed ", "dog bed", "x", "", "a" * 101, None, "Cricket Bat"]) == ["dog bed", "cricket bat"]
    assert len(tasks._clean_keywords([f"keyword {i}" for i in range(100)])) == 60
    assert tasks._clean_keywords(None) == []


@dataclass
class FakeTrends:
    cost_usd: float = 0.022
    seen: list = field(default_factory=list)

    async def fetch_for(self, keywords, max_cost):
        self.seen.append((keywords, max_cost))
        return [{"source": "google_trends", "external_id": f"gt-{k}"} for k in keywords], []


@dataclass
class FakeKeywords:
    last_cost_usd: float = 0.09
    seen: list = field(default_factory=list)
    known: set = field(default_factory=set)

    async def fetch_signals(self, keywords=None):
        self.seen.append(keywords)
        return [{"source": "dataforseo_keywords", "external_id": f"kw-{k}"} for k in keywords], []


@pytest.fixture
def signals(monkeypatch):
    inserted = []

    async def insert(items):
        inserted.extend(items)
        return len(items)

    async def enabled(name):
        return True

    known: set[str] = set()

    async def already_known(keywords):
        return {k for k in keywords if k in known}

    monkeypatch.setattr(tasks, "insert_raw_signals", insert)
    monkeypatch.setattr(tasks, "is_enabled_in_admin", enabled)
    monkeypatch.setattr(tasks, "keyword_volume_signals_known", already_known)
    monkeypatch.setattr(settings, "google_trends_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
    trends, keywords = FakeTrends(), FakeKeywords()
    import app.connectors.dataforseo_keywords as dfs
    import app.connectors.google_trends as gt

    monkeypatch.setattr(gt, "GoogleTrendsConnector", lambda: trends)
    monkeypatch.setattr(dfs, "DataForSeoKeywordsConnector", lambda: keywords)
    keywords.known = known  # a test adds phrases that already have their volume signal
    return inserted, trends, keywords


def test_the_signals_task_collects_for_just_the_given_phrases_and_adds_up_the_cost(signals):
    inserted, trends, keywords = signals
    out = asyncio.run(tasks._collect_for_keywords(["dog bed", "cat toys"], 0.5))
    assert trends.seen == [(["dog bed", "cat toys"], 0.5)] and keywords.seen == [["dog bed", "cat toys"]]
    assert out["google_trends"]["inserted"] == 2 and out["dataforseo_keywords"]["inserted"] == 2 and len(inserted) == 4
    assert out["cost_usd"] == pytest.approx(0.112)


def test_phrases_that_already_have_their_volume_signal_are_not_paid_for_again(signals):
    inserted, trends, keywords = signals
    keywords.known.add("dog bed")
    out = asyncio.run(tasks._collect_for_keywords(["dog bed", "cat toys"], 0.5))
    assert keywords.seen == [["cat toys"]]  # only the new phrase goes to DataForSEO
    assert out["dataforseo_keywords"]["inserted"] == 1 and out["dataforseo_keywords"]["already_known"] == 1


def test_the_scheduled_keyword_job_buys_only_phrases_it_does_not_have_yet(signals, monkeypatch):
    inserted, _, keywords = signals

    async def refresh():
        return []

    monkeypatch.setattr(tasks, "refresh_client_keywords", refresh)
    monkeypatch.setattr(tasks, "active_keywords", lambda: ["dog bed", "cat toys"], raising=False)
    keywords.known.add("dog bed")
    out = asyncio.run(tasks._run_dataforseo_keywords())
    assert keywords.seen == [["cat toys"]] and out["inserted"] == 1 and out["cost_usd"] == 0.09
    # Every phrase known: no paid call. (An empty list must never reach fetch_signals, which reads it as "all of them".)
    keywords.known.add("cat toys")
    out = asyncio.run(tasks._run_dataforseo_keywords())
    assert len(keywords.seen) == 1 and out == {"inserted": 0, "already_known": 2, "cost_usd": 0.0}


def test_when_every_phrase_is_known_the_paid_keyword_call_is_not_made_at_all(signals):
    _, trends, keywords = signals
    keywords.known.update({"dog bed", "cat toys"})
    out = asyncio.run(tasks._collect_for_keywords(["dog bed", "cat toys"], 0.5))
    assert keywords.seen == [] and out["dataforseo_keywords"] == {"inserted": 0, "already_known": 2, "cost_usd": 0.0}
    assert "skipped" not in out["dataforseo_keywords"]  # the API reads "skipped" as "switched off"
    assert out["cost_usd"] == pytest.approx(0.022)  # Google Trends only


def test_the_signals_task_says_what_it_skipped_and_why(signals, monkeypatch):
    monkeypatch.setattr(settings, "google_trends_connector_enabled", False)
    out = asyncio.run(tasks._collect_for_keywords(["dog bed"], 0.5))
    assert out["google_trends"] == {"skipped": "Google Trends is switched off"} and out["dataforseo_keywords"]["inserted"] == 1
    assert asyncio.run(tasks._collect_for_keywords([], 0.5))["note"] == "no keywords"


def test_the_signals_task_skips_the_paid_keyword_run_when_its_budget_is_already_spent(signals):
    _, trends, keywords = signals
    trends.cost_usd = 0.6
    out = asyncio.run(tasks._collect_for_keywords(["dog bed"], 0.5))
    assert out["dataforseo_keywords"] == {"skipped": "this pull's budget is used up"} and keywords.seen == []


def test_one_source_failing_does_not_stop_the_other(signals, monkeypatch):
    _, trends, _ = signals

    async def boom(keywords, max_cost):
        raise RuntimeError("DataForSEO 500")

    monkeypatch.setattr(trends, "fetch_for", boom)
    out = asyncio.run(tasks._collect_for_keywords(["dog bed"], 0.5))
    assert "DataForSEO 500" in out["google_trends"]["failed"] and out["dataforseo_keywords"]["inserted"] == 1


@dataclass
class Counted:
    counters: list = field(default_factory=lambda: [{"platform": "instagram", "hashtag": "dogbed", "posts_total": 887000}])
    failed: list = field(default_factory=list)
    cost_usd: float = 0.0083


@pytest.fixture
def social(monkeypatch):
    log = {"counters": [], "signals": [], "collect_calls": []}

    async def insert_counters(rows):
        log["counters"].extend(rows)
        return len(rows)

    async def insert_signals(items):
        log["signals"].extend(items)
        return len(items)

    async def collect(hashtags, today=None, include_trending=None):
        log["collect_calls"].append((hashtags, include_trending))
        return Counted()

    import app.connectors.apify_counters as counters

    log["counted_today"], log["sampled"] = set(), set()

    async def counted_today(hashtags):
        return log["counted_today"] & set(hashtags)

    async def sampled(keywords, days=3):
        return log["sampled"] & set(keywords)

    monkeypatch.setattr(tasks, "insert_social_counters", insert_counters)
    monkeypatch.setattr(tasks, "insert_raw_signals", insert_signals)
    monkeypatch.setattr(tasks, "hashtags_counted_today", counted_today)
    monkeypatch.setattr(tasks, "keywords_sampled_recently", sampled)
    monkeypatch.setattr(counters, "collect", collect)
    monkeypatch.setattr(settings, "apify_api_token", "test-token")
    monkeypatch.setattr(settings, "social_counters_enabled", True)
    monkeypatch.setattr(settings, "apify_connector_enabled", True)
    return log


class FakeSocial:
    def __init__(self, cost=0.075):
        self.cost = cost
        self.calls = []

    async def drop_disabled_platforms(self):
        return ["apify_instagram"]

    async def fetch_for_keywords(self, keywords, platforms, per_keyword, max_cost_usd):
        self.calls.append((keywords, platforms, per_keyword, max_cost_usd))
        return {
            "apify_tiktok": mod.PlatformResult([{"external_id": "tt1", "metrics": {"views": 5}}], [], cost_usd=self.cost * len(keywords)),
            "apify_youtube": mod.PlatformResult([], ["1 item(s) failed to parse"], cost_usd=0.0),
        }


def test_the_social_task_takes_todays_counters_without_the_trending_feed_and_samples_videos_for_a_few_phrases(social, monkeypatch):
    fake = FakeSocial()
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: fake)
    out = asyncio.run(tasks._collect_social_for_keywords(["dog bed", "cricket bat", "yoga mat"], ["dog bed", "cricket bat"], 2.0))
    assert social["collect_calls"] == [(["dogbed", "cricketbat", "yogamat"], False)]  # the trending feed is extra money, not needed here
    # 8 of each per phrase; the videos get the budget minus what the counters may need (about a cent a phrase, 3 phrases), because both run at once
    assert fake.calls == [(["dog bed", "cricket bat"], ["tiktok", "youtube"], 8, pytest.approx(2.0 - 3 * 0.012))]
    assert out["counters"]["inserted"] == 1 and out["videos"]["apify_tiktok"]["inserted"] == 1 and out["videos"]["switched_off"] == ["apify_instagram"]
    assert out["cost_usd"] == pytest.approx(0.0083 + 0.15)


def test_the_social_task_skips_what_is_switched_off_and_reports_a_reached_budget(social, monkeypatch):
    monkeypatch.setattr(settings, "social_counters_enabled", False)
    out = asyncio.run(tasks._collect_social_for_keywords(["dog bed"], [], 2.0))
    assert out["counters"] == {"skipped": "hashtag counters are switched off"} and out["videos"]["skipped"].startswith("no phrases")

    monkeypatch.setattr(settings, "social_counters_enabled", True)

    async def over_budget(hashtags, today=None, include_trending=None):
        raise mod.ApifyBudgetReached("Apify budget reached: $18.20 used this month of $18.00")

    import app.connectors.apify_counters as counters

    monkeypatch.setattr(counters, "collect", over_budget)
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: FakeSocial())
    out = asyncio.run(tasks._collect_social_for_keywords(["dog bed"], ["dog bed"], 2.0))
    assert "Apify budget reached" in out["counters"]["skipped"]  # and the videos still run: they check the same budget themselves


def test_the_social_task_does_nothing_without_an_apify_token(social, monkeypatch):
    monkeypatch.setattr(settings, "apify_api_token", "")
    assert asyncio.run(tasks._collect_social_for_keywords(["dog bed"], ["dog bed"], 2.0))["note"] == "Apify is not configured"
    assert social["collect_calls"] == []


def test_the_video_pull_is_limited_by_what_is_left_of_the_budget(social, monkeypatch):
    fake = FakeSocial()
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: fake)
    asyncio.run(tasks._collect_social_for_keywords(["dog bed"], ["dog bed"], 0.0083))  # the counters used all of it
    assert fake.calls == []


def test_a_repeat_pull_does_not_pay_again_for_hashtags_counted_today_or_phrases_sampled_in_the_last_days(social, monkeypatch):
    fake = FakeSocial()
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: fake)
    social["counted_today"] = {"dogbed"}
    social["sampled"] = {"dog bed"}
    out = asyncio.run(tasks._collect_social_for_keywords(["dog bed", "cricket bat"], ["dog bed", "cricket bat"], 2.0))
    assert social["collect_calls"] == [(["cricketbat"], False)]
    assert fake.calls[0][0] == ["cricket bat"]
    assert out["counters"]["already_fresh"] == 1 and out["videos"]["already_fresh"] == 1


def test_a_pull_where_everything_is_fresh_calls_apify_for_nothing(social, monkeypatch):
    fake = FakeSocial()
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: fake)
    social["counted_today"] = {"dogbed"}
    social["sampled"] = {"dog bed"}
    out = asyncio.run(tasks._collect_social_for_keywords(["dog bed"], ["dog bed"], 2.0))
    assert social["collect_calls"] == [] and fake.calls == [] and out["cost_usd"] == 0
    assert (out["counters"]["hashtags"], out["counters"]["inserted"], out["counters"]["already_fresh"]) == (0, 0, 1)  # nothing left to ask for
    assert out["videos"] == {"already_fresh": 1}


def test_the_video_runs_ask_for_the_last_week_only_so_old_videos_are_not_paid_for(apify):
    api, _ = apify
    asyncio.run(mod.ApifySocialConnector().fetch_for_keywords(["dog bed"], ["tiktok", "youtube"], 8, max_cost_usd=5.0))
    tiktok = next(i for a, _, i in api.starts if a == "clockworks~tiktok-scraper")
    youtube = next(i for a, _, i in api.starts if a == "streamers~youtube-scraper")
    assert tiktok["searchSection"] == "/video"  # the Actor refuses its video filters without this (found live)
    assert (tiktok["videoSearchDateFilter"], tiktok["videoSearchSorting"], tiktok["resultsPerPage"]) == ("PAST_WEEK", "MOST_LIKED", 8)
    assert (youtube["dateFilter"], youtube["sortingOrder"], youtube["maxResults"]) == ("week", "views", 8)


def test_the_filters_can_be_switched_off(apify, monkeypatch):
    api, _ = apify
    for name in ("apify_tiktok_date_filter", "apify_tiktok_sorting", "apify_youtube_date_filter", "apify_youtube_sorting"):
        monkeypatch.setattr(settings, name, "")
    asyncio.run(mod.ApifySocialConnector().fetch_for_keywords(["dog bed"], ["tiktok", "youtube"], 8, max_cost_usd=5.0))
    tiktok = next(i for a, _, i in api.starts if a == "clockworks~tiktok-scraper")
    youtube = next(i for a, _, i in api.starts if a == "streamers~youtube-scraper")
    assert not ({"searchSection", "videoSearchDateFilter", "videoSearchSorting"} & set(tiktok))
    assert not ({"dateFilter", "sortingOrder"} & set(youtube))


def _slow_platform_runs(monkeypatch, cost, seconds=0.05):
    """Replace one platform run with a slow fake that remembers how many were in flight at once."""
    state = {"started": [], "in_flight": 0, "peak": 0}

    async def fake(self, client, semaphore, platform, cap=None):
        state["started"].append(platform.seeds()[0])
        state["in_flight"] += 1
        state["peak"] = max(state["peak"], state["in_flight"])
        await asyncio.sleep(seconds)
        state["in_flight"] -= 1
        return mod.PlatformResult([], [], cost_usd=cost)

    monkeypatch.setattr(mod.ApifySocialConnector, "_fetch_platform", fake)
    return state


def test_phrases_are_pulled_in_a_rolling_pool_so_a_slow_run_does_not_hold_up_the_rest(apify, monkeypatch):
    monkeypatch.setattr(settings, "apify_max_concurrent_runs", 3)
    state = _slow_platform_runs(monkeypatch, cost=0.01)
    asyncio.run(mod.ApifySocialConnector().fetch_for_keywords([f"phrase {i}" for i in range(9)], ["tiktok"], 8, max_cost_usd=5.0))
    assert len(state["started"]) == 9 and state["peak"] == 3  # all of them, three at a time (never more)


def test_the_budget_is_checked_when_a_run_is_about_to_start_not_when_it_was_queued(apify, monkeypatch):
    monkeypatch.setattr(settings, "apify_max_concurrent_runs", 2)
    state = _slow_platform_runs(monkeypatch, cost=1.0)
    results = asyncio.run(mod.ApifySocialConnector().fetch_for_keywords([f"phrase {i}" for i in range(6)], ["tiktok"], 8, max_cost_usd=1.0))
    assert len(state["started"]) == 2  # the first two started together, then $2.00 was spent and nothing else started
    assert any("stopped at" in note for note in results["apify_tiktok"].failed)


def test_a_long_phrase_is_counted_under_its_own_tag_and_its_broadest_a_short_one_under_one(social, monkeypatch):
    """TikTok answers for any string, so the specific tag of a long phrase may be a made-up one (6 posts). Both are counted and the
    bigger is kept from then on (app/connectors/apify_counters.py tag_for); no cutoff decides what is "real"."""
    fake = FakeSocial()
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: fake)
    out = asyncio.run(tasks._collect_social_for_keywords(["foldable aluminum laptop stand", "dog bed"], [], 2.0))
    assert social["collect_calls"] == [(["foldablealuminumlaptopstand", "laptopstand", "dogbed"], False)]  # the tag in between is not worth a count
    assert out["counters"]["hashtags"] == 3


def test_counters_and_videos_run_at_the_same_time_not_one_after_the_other(social, monkeypatch):
    """Together they took over 15 minutes for 15 phrases; each is minutes of waiting on Apify, so neither waits for the other."""
    import app.connectors.apify_counters as counters

    events = []

    async def slow_collect(hashtags, today=None, include_trending=None):
        events.append("counters start")
        await asyncio.sleep(0.05)
        events.append("counters end")
        return Counted()

    class SlowSocial(FakeSocial):
        async def fetch_for_keywords(self, keywords, platforms, per_keyword, max_cost_usd):
            events.append("videos start")
            await asyncio.sleep(0.05)
            events.append("videos end")
            return await super().fetch_for_keywords(keywords, platforms, per_keyword, max_cost_usd)

    monkeypatch.setattr(counters, "collect", slow_collect)
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: SlowSocial())
    asyncio.run(tasks._collect_social_for_keywords(["dog bed"], ["dog bed"], 2.0))
    assert sorted(events[:2]) == ["counters start", "videos start"] and sorted(events[2:]) == ["counters end", "videos end"]


def test_the_video_budget_leaves_room_for_the_counters_and_a_tiny_budget_skips_the_videos(social, monkeypatch):
    fake = FakeSocial()
    monkeypatch.setattr(mod, "ApifySocialConnector", lambda: fake)
    out = asyncio.run(tasks._collect_social_for_keywords(["a b", "c d", "e f"], ["a b"], 0.03))  # 3 phrases reserve $0.036 for counters
    assert fake.calls == [] and out["videos"] == {"skipped": "this pull's budget is used up"}
