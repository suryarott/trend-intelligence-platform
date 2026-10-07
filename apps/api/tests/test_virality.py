"""Virality of a topic from public social counts: weekly growth of hashtag totals and the views per day of recent videos.
Pure functions, no database (app/virality.py)."""

import math
from datetime import date, datetime, timedelta, timezone

import pytest

from app.virality import growth_score, label_for, velocity_score, virality, weekly_growth_pct

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)
D = date(2026, 10, 6)


def video(views, days_old, likes=0, comments=0, shares=0):
    return {"views": views, "likes": likes, "comments": comments, "shares": shares, "published_at": NOW - timedelta(days=days_old)}


def counter(platform, days_ago, posts, views=None):
    return {"platform": platform, "captured_on": D - timedelta(days=days_ago), "posts_total": posts, "views_total": views}


def test_weekly_growth_is_scaled_to_a_week_whatever_the_gap():
    assert weekly_growth_pct([(D - timedelta(days=7), 1000), (D, 1100)]) == pytest.approx(10.0)
    assert weekly_growth_pct([(D - timedelta(days=14), 1000), (D, 1210)]) == pytest.approx(10.0)


def test_snapshots_closer_than_five_days_or_with_an_empty_start_say_nothing():
    assert weekly_growth_pct([(D - timedelta(days=4), 1000), (D, 5000)]) is None
    assert weekly_growth_pct([(D - timedelta(days=7), 0), (D, 5000)]) is None
    assert weekly_growth_pct([(D, 5000)]) is None


def test_growth_score_steps_up_with_weekly_growth_and_blends_platforms_by_weight():
    flat, _ = growth_score([counter("tiktok", 7, 1000), counter("tiktok", 0, 1000)])
    two, _ = growth_score([counter("tiktok", 7, 1000), counter("tiktok", 0, 1020)])
    ten, _ = growth_score([counter("tiktok", 7, 1000), counter("tiktok", 0, 1100)])
    assert (flat, round(two), round(ten)) == (0, 50, 100)
    # TikTok (weight .6) at 100 and Instagram (.4) at 0 -> 60
    both, growth = growth_score([counter("tiktok", 7, 1000), counter("tiktok", 0, 1100), counter("instagram", 7, 1000), counter("instagram", 0, 1000)])
    assert both == pytest.approx(60) and growth == {"tiktok": 10.0, "instagram": 0.0}


def test_velocity_uses_the_median_of_the_best_videos_and_needs_three():
    assert velocity_score([video(1_000_000, 2), video(900_000, 2)], NOW)[0] is None
    score, detail = velocity_score([video(100_000, 2)] * 5, NOW)  # 50,000 views a day
    assert score == pytest.approx((math.log10(50_000) - 2.0) / 3.7 * 100) and detail["videos"] == 5 and detail["views_per_day"] == 50_000


def test_videos_that_are_too_new_too_old_or_unviewed_are_ignored_and_engagement_adds_a_bonus():
    junk = [video(5_000_000, 0.05), video(5_000_000, 30), video(0, 2), {"views": 100, "published_at": None}]
    assert velocity_score(junk + [video(50_000, 2)] * 2, NOW)[0] is None  # only two usable
    plain, _ = velocity_score([video(50_000, 2)] * 3, NOW)
    engaged, detail = velocity_score([video(50_000, 2, likes=4000, comments=500, shares=500)] * 3, NOW)
    assert engaged == pytest.approx(plain + 10) and detail["response_rate_pct"] == 10.0


@pytest.mark.parametrize("score,key", [(100, "taking_off"), (75, "taking_off"), (74, "heating_up"), (50, "heating_up"), (49, "steady"), (25, "steady"), (24, "quiet"), (0, "quiet")])
def test_labels(score, key):
    assert label_for(score)[0] == key


def test_no_data_is_building_a_baseline_not_zero():
    out = virality([], [], "rising", NOW)
    assert out["score"] is None and out["label"] == "building" and out["basis"] is None and out["agrees_with_google"] is None


def test_one_snapshot_leans_on_video_velocity_and_reports_the_latest_counts():
    out = virality([counter("tiktok", 0, 120_000, 9_000_000)], [video(200_000, 1)] * 4, "rising", NOW)
    assert out["basis"] == "velocity" and out["label"] == "taking_off" and out["agrees_with_google"] == "agree"
    assert out["latest"] == {"tiktok_posts": 120_000, "tiktok_views": 9_000_000}


def test_growth_and_velocity_are_averaged_when_both_exist():
    out = virality([counter("tiktok", 7, 1000), counter("tiktok", 0, 1100)], [video(50_000, 2)] * 3, None, NOW)
    velocity = (math.log10(25_000) - 2.0) / 3.7 * 100  # 50,000 views over 2 days = 25,000 a day
    assert out["basis"] == "both" and out["score"] == round((100 + velocity) / 2)


def test_social_disagreeing_with_google_is_flagged_both_ways():
    hot = [video(200_000, 1)] * 3
    assert virality([], hot, "falling", NOW)["agrees_with_google"] == "disagree"
    assert virality([], [video(300, 2)] * 3, "rising", NOW)["agrees_with_google"] == "disagree"
    assert virality([], [video(300, 2)] * 3, "falling", NOW)["agrees_with_google"] == "agree"
    assert virality([], [video(3_000, 2)] * 3, "rising", NOW)["agrees_with_google"] is None  # in between: no claim


def test_with_one_count_and_no_videos_it_says_when_the_second_count_makes_growth_measurable():
    out = virality([counter("tiktok", 2, 5000)], [], None, NOW)
    assert out["label"] == "building" and out["next_count_on"] == D - timedelta(days=2) + timedelta(days=6)
    assert virality([counter("tiktok", 8, 5000), counter("tiktok", 0, 5100)], [], None, NOW)["next_count_on"] is None  # growth exists
    assert virality([], [], None, NOW)["next_count_on"] is None  # nothing counted yet: no date to promise
