"""Apify connector against a mocked Apify API (httpx.MockTransport) — no
network, no token, no spend. Each Actor's canned dataset reproduces a
behaviour seen in the 2026-09-26 live runs (dropped poll connection,
failed run with partial data, 402, provisional-then-settled cost, -1
sentinel counts, null repin counts)."""

import asyncio
import itertools
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.connectors import apify_social as mod

LONG = "word " * 100
RECENT = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
DATASETS = {
    "trudax~reddit-scraper-lite": [
        {"id": "t3_abc", "title": "Best trail shoes?", "communityName": "r/Fitness", "upVotes": 100, "numberOfComments": 20, "dataType": "post",
         "url": "https://www.reddit.com/r/Fitness/comments/abc/best_trail_shoes/", "createdAt": RECENT},
        {"id": "t5_x", "dataType": "community", "title": "Fitness"},
    ],
    "apify~instagram-hashtag-scraper": [{"id": "ig1", "caption": LONG, "likesCount": -1, "commentsCount": 5}],
    "clockworks~tiktok-scraper": [{"id": "tt1", "text": "sandals haul", "diggCount": 1000, "commentCount": 10, "shareCount": 5, "playCount": 999999}],
    "apidojo~tweet-scraper": [{"id": "x1", "text": "new earbuds drop", "likeCount": 7, "retweetCount": 2, "replyCount": 1}],
    "streamers~youtube-scraper": [
        {"id": "yt1", "title": "hiking gear review", "channelName": "OutdoorGuy", "likes": 300, "commentsCount": 40},
        # Malformed: a non-numeric count must skip THIS item only.
        {"id": "yt2", "title": "broken counts", "likes": "lots", "commentsCount": 1},
        # Live: a "top" search returned a 2022 video — dropped as stale.
        {"id": "yt3", "title": "old but popular", "likes": 5, "date": "2022-04-07T14:59:56.000Z"},
        "not-a-dict",
    ],
    "bovi~pinterest-scraper": [{"id": "pin1", "title": "", "description": "skincare shelf ideas", "repin_count": None}],
    "themineworks~threads-scraper": [{"post_id": "th1", "text": "protein powder tier list", "like_count": 3, "reply_count": 1, "repost_count": 0}],
}


class FakeApify:
    def __init__(self):
        self.run_ids = itertools.count()
        self.runs = {}
        self.starts = []  # (actor, params, input)
        self.dropped_instagram_poll = False
        self.payment_required = set()  # actors answered with 402 at run start
        self.aborted = []
        self.stuck = False
        self.completed = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.headers.get("authorization") == "Bearer test-token"
        if request.method == "POST" and path.endswith("/runs"):
            actor = path.split("/acts/")[1].split("/")[0]
            assert "/" not in actor and "~" in actor, actor
            self.starts.append((actor, dict(request.url.params), json.loads(request.content)))
            if actor in self.payment_required:
                return httpx.Response(402, json={"error": {"type": "payment-required", "message": "Not enough usage credit"}})
            rid = f"r{next(self.run_ids)}"
            self.runs[rid] = actor
            return httpx.Response(201, json={"data": {"id": rid, "status": "READY", "defaultDatasetId": f"ds-{rid}"}})
        if request.method == "POST" and path.endswith("/abort"):
            self.aborted.append(path)
            return httpx.Response(200, json={"data": {}})
        if path.startswith("/v2/actor-runs/"):
            rid = path.rsplit("/", 1)[1]
            actor = self.runs[rid]
            if actor.startswith("apify~insta") and not self.dropped_instagram_poll:
                self.dropped_instagram_poll = True
                raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
            if self.stuck and not self.aborted:
                return httpx.Response(200, json={"data": {"id": rid, "status": "RUNNING", "defaultDatasetId": f"ds-{rid}"}})
            status, msg = ("FAILED", "Actor crashed") if actor.startswith("clockworks") else ("SUCCEEDED", "ok")
            if self.aborted:
                status, msg = "ABORTED", "aborted"
            usage = 0.03 if rid in self.completed else 0.01  # provisional first, settled later
            self.completed.add(rid)
            return httpx.Response(200, json={"data": {"id": rid, "status": status, "statusMessage": msg,
                                                      "defaultDatasetId": f"ds-{rid}", "usageTotalUsd": usage}})
        if path == "/v2/users/me/usage/monthly":
            return httpx.Response(200, json={"data": {"totalUsageCreditsUsdAfterVolumeDiscount": 0.5}})
        if path.startswith("/v2/datasets/"):
            rid = path.split("/")[3][3:]
            return httpx.Response(200, json=DATASETS[self.runs[rid]])
        raise AssertionError(f"unexpected {request.method} {path}")


@pytest.fixture
def fake(monkeypatch):
    api = FakeApify()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(api), **kw))

    async def always(*a, **k):
        return True

    monkeypatch.setattr(mod, "try_reserve", always)
    monkeypatch.setattr(mod, "COST_SETTLE_SECONDS", 0)
    monkeypatch.setattr(settings, "apify_connector_enabled", True)
    monkeypatch.setattr(settings, "apify_api_token", "test-token")
    monkeypatch.setattr(settings, "apify_max_items_per_platform", 10)
    monkeypatch.setattr(settings, "apify_max_charge_usd_per_run", 0.5)
    monkeypatch.setattr(settings, "apify_platforms", "reddit,instagram,tiktok,x,youtube,pinterest,threads")
    # These tests exercise the original behaviour (fixed category keyword lists, Reddit included); the client-only
    # default is covered in tests/test_apify_client_only.py.
    monkeypatch.setattr(settings, "apify_client_keywords_only", False)
    return api


def _fetch():
    connector = mod.ApifySocialConnector()
    return connector, asyncio.run(connector.fetch_all())


def test_refuses_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "apify_connector_enabled", False)
    with pytest.raises(RuntimeError):
        mod.ApifySocialConnector()


def test_full_pull(fake):
    fake.payment_required.add("apidojo~tweet-scraper")
    connector, results = _fetch()

    reddit_actor, reddit_params, reddit_input = next(s for s in fake.starts if s[0].startswith("trudax"))
    assert reddit_input["skipComments"] and reddit_input["skipCommunity"] and reddit_input["skipUserPosts"]
    assert reddit_input["includeMediaLinks"] and reddit_input["includeNSFW"] is False
    assert reddit_input["startUrls"][0]["url"].endswith("/hot/")
    # Apify-enforced hard caps on every run start.
    for _, params, _ in fake.starts:
        assert params["timeout"] == "600" and params["waitForFinish"] == "0"
        assert float(params["maxTotalChargeUsd"]) == 0.5
        assert int(params["maxItems"]) >= 1
    assert reddit_params["maxItems"] == "10"

    # Dropped poll connection retried, data kept.
    assert fake.dropped_instagram_poll and len(results["apify_instagram"].signals) == 1
    assert not results["apify_instagram"].failed
    # Failed run's already-billed partial data kept, failure still reported.
    tt = results["apify_tiktok"]
    assert len(tt.signals) == 1 and tt.failed == ["run FAILED: Actor crashed"] and tt.signals[0]["engagement"] == 1015
    # 402 isolated to X; every other platform still ran.
    assert results["apify_x"].signals == [] and "Not enough usage credit" in results["apify_x"].failed[0]
    reddit = results["apify_reddit"].signals
    assert len(reddit) == 1
    r = reddit[0]
    assert (r["source"], r["external_id"], r["raw_text"], r["engagement"]) == (
        "apify_reddit", "apify_reddit-t3_abc", "r/Fitness: Best trail shoes?", 120)
    # Migration 0037 evidence: link, publish time, the seed that found it,
    # separate metrics, and which Actor run collected it.
    assert r["url"] == "https://www.reddit.com/r/Fitness/comments/abc/best_trail_shoes/"
    assert r["published_at"].tzinfo is not None and r["published_at"] < datetime.now(timezone.utc)
    assert r["query"] == "Fitness" and r["metrics"] == {"upvotes": 100, "comments": 20}
    assert r["collector"] == "trudax/reddit-scraper-lite" and r["collector_run_id"].startswith("r")
    assert r["query_set_version"] == mod.QUERY_SET_VERSION
    assert results["apify_youtube"].stale_dropped == 1
    # Threads' single-query runs stamp the run's query on each item.
    assert results["apify_threads"].signals[0]["query"]
    assert results["apify_pinterest"].signals[0]["engagement"] is None  # null -> NULL, not 0
    assert results["apify_instagram"].signals[0]["engagement"] == 5  # -1 sentinel ignored
    # Malformed YouTube item skipped and reported; the good one kept.
    yt = results["apify_youtube"]
    assert [s["external_id"] for s in yt.signals] == ["apify_youtube-yt1"]
    assert len(yt.failed) == 1 and yt.failed[0].startswith("1 item(s) failed to parse")
    # Settled (0.03), not provisional (0.01), costs; monthly total read.
    assert abs(results["apify_threads"].cost_usd - 0.18) < 1e-9  # 6 runs x $0.03
    assert connector.monthly_usage_usd == 0.5


def test_small_cap_never_over_requests(fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_max_items_per_platform", 3)
    monkeypatch.setattr(settings, "apify_platforms", "pinterest,threads")
    _fetch()
    pin_input = next(i for a, _, i in fake.starts if a.startswith("bovi"))
    assert len(pin_input["keywords"]) * pin_input["maxItems"] <= 3
    threads_runs = [i for a, _, i in fake.starts if a.startswith("themineworks")]
    assert sum(r["maxPosts"] for r in threads_runs) <= 3


def test_x_capped_at_five_queries(fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_platforms", "x")
    monkeypatch.setattr(settings, "ingestion_query_categories", "footwear,outdoor")  # 12 keywords
    _fetch()
    x_input = next(i for a, _, i in fake.starts if a.startswith("apidojo"))
    assert len(x_input["searchTerms"]) <= 5


def test_fit_seeds_rotates_daily():
    seeds = list("abcdef")
    day1 = mod._fit_seeds(seeds, 4, date(2026, 9, 27))
    day2 = mod._fit_seeds(seeds, 4, date(2026, 9, 28))
    assert len(day1) == len(day2) == 4 and day1 != day2
    assert mod._fit_seeds(seeds, 10) == seeds
    covered = set()
    for d in range(1, 4):
        covered |= set(mod._fit_seeds(seeds, 4, date(2026, 10, d)))
    assert covered == set(seeds)


def test_one_platform_crash_does_not_lose_others(fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_platforms", "reddit,tiktok")
    real = mod.ApifySocialConnector._fetch_platform

    async def boom(self, client, semaphore, platform):
        if platform.key == "tiktok":
            raise ValueError("unexpected")
        return await real(self, client, semaphore, platform)

    monkeypatch.setattr(mod.ApifySocialConnector, "_fetch_platform", boom)
    _, results = _fetch()
    assert len(results["apify_reddit"].signals) == 1
    assert results["apify_tiktok"].failed == ["ValueError: unexpected"]


def test_stuck_run_is_aborted(fake, monkeypatch):
    fake.stuck = True
    monkeypatch.setattr(mod, "POLL_DEADLINE_SECONDS", -1)
    monkeypatch.setattr(settings, "apify_platforms", "x")
    _, results = _fetch()
    stuck = results["apify_x"]
    assert fake.aborted and stuck.failed == ["run ABORTED: aborted"] and len(stuck.signals) == 1


def test_timestamp_formats():
    assert mod._ts("2026-09-27T16:00:33.000Z") == datetime(2026, 9, 27, 16, 0, 33, tzinfo=timezone.utc)
    assert mod._ts("2026-09-15T11:23:27+00:00") == datetime(2026, 9, 15, 11, 23, 27, tzinfo=timezone.utc)
    assert mod._ts("Sun Mar 31 16:15:28 +0000 2024") == datetime(2024, 3, 31, 16, 15, 28, tzinfo=timezone.utc)
    assert mod._ts("1790469542") == mod._ts(1790469542) == datetime.fromtimestamp(1790469542, tz=timezone.utc)
    assert mod._ts("not a date") is None and mod._ts(None) is None


def test_stale_filter_can_be_disabled(fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_max_item_age_days", 0)
    monkeypatch.setattr(settings, "apify_platforms", "youtube")
    _, results = _fetch()
    assert results["apify_youtube"].stale_dropped == 0 and len(results["apify_youtube"].signals) == 2


def test_admin_kill_switch_drops_platforms(fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_platforms", "reddit,tiktok,x")

    async def only_reddit(names):
        return {n for n in names if n == "apify_reddit"}

    monkeypatch.setattr(mod, "enabled_in_admin", only_reddit)
    connector = mod.ApifySocialConnector()
    dropped = asyncio.run(connector.drop_disabled_platforms())
    assert sorted(dropped) == ["apify_tiktok", "apify_x"]
    results = asyncio.run(connector.fetch_all())
    assert list(results) == ["apify_reddit"]
    assert {a for a, _, _ in fake.starts} == {"trudax~reddit-scraper-lite"}  # disabled ones never started/billed


def test_the_author_audience_is_kept_with_a_tiktok_and_a_youtube_video_when_the_actor_gives_it():
    from app.connectors.apify_social import _parse_tiktok, _parse_youtube

    tt = _parse_tiktok({"id": "t1", "text": "dog bed", "diggCount": 5, "playCount": 4_100_000, "authorMeta": {"name": "x", "fans": 393_000}})
    assert tt.metrics["followers"] == 393_000 and tt.metrics["views"] == 4_100_000
    yt = _parse_youtube({"id": "y1", "title": "dog bed review", "viewCount": 9000, "numberOfSubscribers": 12_000})
    assert yt.metrics["followers"] == 12_000
    # an actor version without the field, or with an author block of None, loses nothing else
    assert "followers" not in _parse_tiktok({"id": "t2", "text": "dog bed", "playCount": 10, "authorMeta": None}).metrics
    assert "followers" not in _parse_youtube({"id": "y2", "title": "t", "viewCount": 10}).metrics


def test_creator_roster_searches_only_tiktok_and_youtube_and_tags_what_it_finds(fake):
    connector = mod.ApifySocialConnector()
    results = asyncio.run(connector.fetch_creator_roster(["Marques Brownlee MKBHD", "Unbox Therapy"]))

    assert {actor for actor, _, _ in fake.starts} == {"clockworks~tiktok-scraper", "streamers~youtube-scraper"}
    for _, params, run_input in fake.starts:
        assert float(params["maxTotalChargeUsd"]) == 0.5  # the same per-run ceiling as the client pulls
        assert "Unbox Therapy" in json.dumps(run_input)  # the roster names are what is searched
    assert set(results) == {"apify_tiktok", "apify_youtube"}
    assert results["apify_tiktok"].failed  # the fake TikTok actor crashes: reported, not raised
    youtube = results["apify_youtube"].signals
    assert youtube and all(s["query_set_version"] == "creator-roster-2026-10-10.1" for s in youtube)
