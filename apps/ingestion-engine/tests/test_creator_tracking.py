"""Tracking the approved e-commerce creators (app/connectors/creator_tracking.py, the daily task, tracked_creators in the database):
what each Actor is asked, which posts are kept and how they are stored, the stops, and who is due."""

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
import pytest

from app import db, tasks
from app.config import settings
from app.connectors import creator_tracking as ct

CREATORS = [{"id": "c1", "handle": "simplysalfinds", "profile_url": "https://www.tiktok.com/@simplysalfinds"},
            {"id": "c2", "handle": "tobesfinds", "profile_url": "https://www.tiktok.com/@tobesfinds"}]


def test_each_platform_is_asked_for_the_newest_posts_of_exactly_these_creators():
    assert ct.tracking_input("TikTok", CREATORS, 3) == {"profiles": ["simplysalfinds", "tobesfinds"], "resultsPerPage": 3, "profileSorting": "latest",
                                                        "excludePinnedPosts": True, "shouldDownloadVideos": False, "shouldDownloadCovers": False}
    assert ct.tracking_input("Instagram", CREATORS, 2) == {"username": ["simplysalfinds", "tobesfinds"], "resultsLimit": 2, "skipPinnedPosts": True}
    yt = [{"id": "y", "handle": "sheawhitney", "profile_url": "https://www.youtube.com/@SheaWhitney"}]
    assert ct.tracking_input("YouTube", yt, 3) == {"startUrls": [{"url": "https://www.youtube.com/@SheaWhitney"}], "maxResults": 3}


def tiktok_post(author, post_id, text="Amazon finds: slow feeder bowl", fans=3_100_000):
    return {"id": post_id, "text": text, "authorMeta": {"name": author, "fans": fans}, "diggCount": 10, "commentCount": 2, "shareCount": 1,
            "playCount": 5000, "webVideoUrl": f"https://www.tiktok.com/@{author}/video/{post_id}", "createTimeISO": "2026-10-13T10:00:00.000Z"}


def test_posts_are_stored_as_the_creators_own_and_a_strangers_post_is_dropped():
    rows, followers = ct.to_signals("TikTok", [tiktok_post("SimplySalFinds", "1"), tiktok_post("stranger", "2"), {"id": "3", "authorMeta": {"name": "tobesfinds"}}],
                                    CREATORS, "run-1")
    (row,) = rows  # the stranger's post dropped, the one without text dropped by the shared parser
    assert (row["source"], row["external_id"], row["query"], row["query_set_version"], row["collector_run_id"]) == (
        "apify_tiktok", "apify_tiktok-creator-1", "simplysalfinds", ct.QUERY_SET_VERSION, "run-1")
    assert row["raw_text"].startswith("TikTok: Amazon finds") and row["metrics"]["creator"] == "simplysalfinds" and row["metrics"]["views"] == 5000
    assert followers == {"c1": 3_100_000}


def test_instagram_and_youtube_posts_find_their_creator_too():
    ig = [{"id": "i1", "caption": "loving this lamp", "ownerUsername": "Teresalaucar", "likesCount": 5, "url": "https://www.instagram.com/p/i1/"}]
    rows, _ = ct.to_signals("Instagram", ig, [{"id": "t", "handle": "teresalaucar", "profile_url": "x"}], "r")
    assert [r["external_id"] for r in rows] == ["apify_instagram-creator-i1"]
    yt = [{"id": "v1", "title": "Amazon must haves", "channelName": "Shea Whitney", "channelUrl": "https://www.youtube.com/@SheaWhitney",
           "numberOfSubscribers": 1_760_000, "viewCount": 9}]
    rows, followers = ct.to_signals("YouTube", yt, [{"id": "s", "handle": "sheawhitney", "profile_url": "https://www.youtube.com/@SheaWhitney"}], "r")
    assert rows[0]["query"] == "sheawhitney" and followers == {"s": 1_760_000}


class Stub:
    def __init__(self, monkeypatch, due=None, error=None):
        self.inserted, self.marked, self.asked = [], [], []
        monkeypatch.setattr(settings, "creator_tracking_enabled", True)
        monkeypatch.setattr(settings, "apify_api_token", "token")
        outer = self

        async def due_creators(platform, days, limit, today):
            return (due or {}).get(platform, [])

        async def track(asked, today):
            outer.asked.append(asked)
            if error:
                raise error
            return ct.TrackingResult(signals=[{"x": 1}], followers={"c1": 5}, tracked_ids=[c["id"] for cs in asked.values() for c in cs], failed=[], cost_usd=0.3)

        async def insert(rows):
            outer.inserted.extend(rows)
            return len(rows)

        async def mark(ids, today, followers=None):
            outer.marked.append((ids, followers))

        monkeypatch.setattr(tasks, "due_creators", due_creators)
        monkeypatch.setattr(ct, "track", track)
        monkeypatch.setattr(tasks, "insert_raw_signals", insert)
        monkeypatch.setattr(tasks, "mark_creators_tracked", mark)


def test_the_task_reads_only_the_due_creators_stores_their_posts_and_marks_them(monkeypatch):
    stub = Stub(monkeypatch, due={"TikTok": CREATORS})
    out = asyncio.run(tasks._run_creator_tracking())
    assert stub.asked == [{"TikTok": CREATORS, "Instagram": [], "YouTube": []}]
    assert stub.inserted == [{"x": 1}] and stub.marked == [(["c1", "c2"], {"c1": 5})]
    assert out["tracked"] == 2 and out["cost_usd"] == 0.3 and out["due"] == {"TikTok": 2, "Instagram": 0, "YouTube": 0}


@pytest.mark.parametrize("what", ["off", "no token", "nobody due", "budget"])
def test_the_task_pays_for_nothing_when_off_out_of_budget_or_nobody_is_due(monkeypatch, what):
    from app.connectors.apify_social import ApifyBudgetReached

    stub = Stub(monkeypatch, due={} if what == "nobody due" else {"TikTok": CREATORS},
                error=ApifyBudgetReached("Apify budget reached") if what == "budget" else None)
    if what == "off":
        monkeypatch.setattr(settings, "creator_tracking_enabled", False)
    if what == "no token":
        monkeypatch.setattr(settings, "apify_api_token", "")
    out = asyncio.run(tasks._run_creator_tracking())
    assert stub.inserted == [] and stub.marked == []
    if what in ("off", "no token", "nobody due"):
        assert stub.asked == []
    assert out.get("skipped_disabled") or out == {"due": 0}


ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


@pytest.mark.skipif(not ADMIN_DSN, reason="needs TEST_ADMIN_DATABASE_URL")
def test_discovery_adds_pending_creators_keeps_an_admins_decision_and_only_approved_due_creators_are_read():
    tag = uuid.uuid4().hex[:6]
    today = datetime.now(timezone.utc).date()

    def cand(handle, followers=50_000):
        return {"platform": "TikTok", "handle": f"zz{tag}{handle}", "name": handle, "followers": followers,
                "profile_url": f"https://www.tiktok.com/@zz{tag}{handle}", "selling_signals": ["shopping words in bio"]}

    async def run():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            assert await db.save_creator_candidates([cand("A"), cand("b"), cand("c"), cand("d")]) == 4
            assert await conn.fetchval("SELECT count(*) FROM tracked_creators WHERE handle LIKE $1 AND status = 'pending' AND source = 'discovery'", f"zz{tag}%") == 4
            assert await conn.fetchval("SELECT handle FROM tracked_creators WHERE name = 'A' AND handle LIKE $1", f"zz{tag}%") == f"zz{tag}a"  # lower case
            await conn.execute("UPDATE tracked_creators SET status = 'approved' WHERE handle IN ($1, $2)", f"zz{tag}a", f"zz{tag}b")
            await conn.execute("UPDATE tracked_creators SET status = 'rejected' WHERE handle = $1", f"zz{tag}c")
            assert await db.save_creator_candidates([cand("a", 99_000), cand("c")]) == 0  # found again: refreshed, not re-added
            rows = dict(await conn.fetch("SELECT handle, status FROM tracked_creators WHERE handle LIKE $1", f"zz{tag}%"))
            assert rows == {f"zz{tag}a": "approved", f"zz{tag}b": "approved", f"zz{tag}c": "rejected", f"zz{tag}d": "pending"}  # decisions stand
            assert await conn.fetchval("SELECT followers FROM tracked_creators WHERE handle = $1", f"zz{tag}a") == 99_000

            await conn.execute("UPDATE tracked_creators SET last_tracked_on = $2 WHERE handle = $1", f"zz{tag}b", today - timedelta(days=2))
            due = [c["handle"] for c in await db.due_creators("TikTok", 6, 500, today) if c["handle"].startswith(f"zz{tag}")]
            assert due == [f"zz{tag}a"]  # b was read 2 days ago, c is rejected, d is not approved yet
            ids = [c["id"] for c in await db.due_creators("TikTok", 6, 500, today) if c["handle"] == f"zz{tag}a"]
            await db.mark_creators_tracked(ids, today, {ids[0]: 123_456})
            assert [c for c in await db.due_creators("TikTok", 6, 500, today) if c["handle"].startswith(f"zz{tag}")] == []
            assert tuple(await conn.fetchrow("SELECT last_tracked_on, followers FROM tracked_creators WHERE handle = $1", f"zz{tag}a")) == (today, 123_456)
        finally:
            await conn.execute("DELETE FROM tracked_creators WHERE handle LIKE $1", f"zz{tag}%")
            await conn.close()

    asyncio.run(run())


def test_the_schedule_reads_creators_daily_at_three_pm_utc():
    from app.celery_app import celery_app

    schedule = celery_app.conf.beat_schedule["run-creator-tracking"]["schedule"]
    assert schedule.hour == {15} and schedule.minute == {0}
