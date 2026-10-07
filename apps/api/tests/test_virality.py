"""Social attention for a topic (app/virality.py): reach (views a day of recent videos, ranked among the products we track) and momentum
(weekly change in a hashtag's posts). Pure functions, no database. There is no score and no label: the evidence (docs/THRESHOLD_EVIDENCE.md)
shows the velocity measures size, not momentum, so nothing here calls a topic "taking off"."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.virality import MIN_PANEL_FOR_SIZE_FIT, attention_vs_size, growth_by_platform, rank_in_panel, social_reading, velocity, weekly_growth_pct

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)
D = date(2026, 10, 6)


def video(views, days_old, likes=0, comments=0, shares=0):
    return {"views": views, "likes": likes, "comments": comments, "shares": shares, "published_at": NOW - timedelta(days=days_old)}


def counter(platform, days_ago, posts, views=None):
    return {"platform": platform, "captured_on": D - timedelta(days=days_ago), "posts_total": posts, "views_total": views}


# --- momentum: the weekly change between two counts ---------------------------------------------------------------------------


def test_weekly_growth_is_scaled_to_a_week_whatever_the_gap():
    assert weekly_growth_pct([(D - timedelta(days=7), 1000), (D, 1100)]) == pytest.approx(10.0)
    assert weekly_growth_pct([(D - timedelta(days=14), 1000), (D, 1210)]) == pytest.approx(10.0)


def test_counts_closer_than_five_days_or_with_an_empty_start_say_nothing():
    assert weekly_growth_pct([(D - timedelta(days=4), 1000), (D, 5000)]) is None
    assert weekly_growth_pct([(D - timedelta(days=7), 0), (D, 5000)]) is None
    assert weekly_growth_pct([(D, 5000)]) is None


def test_growth_is_the_latest_stretch_not_the_whole_history():
    """A tag that grew fivefold over three months and then stopped must read as stopped (the first version averaged all of it: +14.4%)."""
    flat_now = [(D - timedelta(days=84), 1000), (D - timedelta(days=7), 5000), (D, 5000)]
    assert weekly_growth_pct(flat_now) == pytest.approx(0.0)
    still_growing = [(D - timedelta(days=84), 1000), (D - timedelta(days=7), 5000), (D, 5500)]
    assert weekly_growth_pct(still_growing) == pytest.approx(10.0)


def test_an_extra_count_a_day_before_the_newest_is_skipped_for_one_far_enough_back():
    counts = [(D - timedelta(days=7), 1000), (D - timedelta(days=1), 1090), (D, 1100)]
    assert weekly_growth_pct(counts) == pytest.approx(10.0)  # newest against the one 7 days back, not 1 day back


def test_growth_is_worked_out_per_platform():
    out = growth_by_platform([counter("tiktok", 7, 1000), counter("tiktok", 0, 1100), counter("instagram", 7, 1000), counter("instagram", 0, 1000), counter("x", 0, 5)])
    assert out == {"tiktok": 10.0, "instagram": 0.0}


# --- reach: views a day of recent videos, as of when they were collected --------------------------------------------------------


def test_velocity_is_the_median_of_the_five_fastest_videos_and_needs_three():
    assert velocity([video(1_000_000, 2), video(900_000, 2)], NOW) is None
    reading = velocity([video(100_000, 2)] * 5, NOW)  # 50,000 views a day
    assert reading["views_per_day"] == 50_000 and reading["videos"] == 5
    mixed = velocity([video(100_000, 2)] * 5 + [video(10, 2)] * 20, NOW)  # only the fastest five count
    assert mixed["views_per_day"] == 50_000


def test_videos_too_new_too_old_or_unviewed_are_ignored_and_the_response_rate_is_reported_not_scored():
    junk = [video(5_000_000, 0.05), video(5_000_000, 30), video(0, 2), {"views": 100, "published_at": None}]
    assert velocity(junk + [video(50_000, 2)] * 2, NOW) is None  # only two usable
    plain = velocity([video(50_000, 2)] * 3, NOW)
    engaged = velocity([video(50_000, 2, likes=4000, comments=500, shares=500)] * 3, NOW)
    assert engaged["views_per_day"] == plain["views_per_day"] == 25_000  # a high response rate does not change the number
    assert engaged["response_rate_pct"] == 10.0 and plain["response_rate_pct"] == 0.0
    assert engaged["measured_at"] == NOW.isoformat()


def test_rank_is_the_place_among_the_products_we_track_and_ties_share_a_place():
    panel = {"a": 500.0, "b": 4000.0, "c": 4000.0, "d": 90_000.0}
    assert rank_in_panel("d", 90_000.0, panel) == (1, 4)
    assert rank_in_panel("b", 4000.0, panel) == (2, 4) and rank_in_panel("c", 4000.0, panel) == (2, 4)  # tied
    assert rank_in_panel("a", 500.0, panel) == (4, 4)
    assert rank_in_panel("new", 10_000.0, panel) == (2, 5)  # not in the panel yet: still counted


# --- the whole reading ----------------------------------------------------------------------------------------------------------


def test_nothing_collected_is_nothing_measured_and_there_is_no_score_or_label():
    out = social_reading("dog bed", [], [], {"a": 100.0}, NOW)
    assert out["reach"]["views_per_day"] is None and out["reach"]["rank"] is None and out["reach"]["videos"] == 0
    assert out["momentum"] == {"growth_pct": {}, "primary": None, "next_count_on": None}
    assert set(out) == {"reach", "momentum"}  # no score, no label, no "agrees with Google": nothing that is a verdict
    assert not ({"score", "label"} & set(out["reach"]))


def test_one_count_says_when_the_second_makes_growth_measurable():
    out = social_reading("dog bed", [counter("tiktok", 2, 5000, 9_000_000)], [], {}, NOW)
    assert out["momentum"]["growth_pct"] == {} and out["momentum"]["next_count_on"] == D - timedelta(days=2) + timedelta(days=6)
    assert out["reach"]["tiktok_views"] == 9_000_000 and out["reach"]["tiktok_posts"] == 5000


def test_with_two_counts_momentum_is_the_number_and_its_primary_is_the_platform_with_the_biggest_count():
    counters = [counter("tiktok", 7, 1000, 1), counter("tiktok", 0, 1100, 2), counter("instagram", 7, 800_000), counter("instagram", 0, 808_000)]
    out = social_reading("dog bed", counters, [], {}, NOW)
    assert out["momentum"]["growth_pct"] == {"tiktok": 10.0, "instagram": 1.0} and out["momentum"]["primary"] == "instagram"  # 808,000 posts resolve best
    assert out["momentum"]["next_count_on"] is None


def test_reach_carries_the_rank_the_number_and_when_it_was_measured():
    panel = {"dog bed": 25_000.0, "yoga mat": 90_000.0, "usb c cable": 4_000.0}
    out = social_reading("dog bed", [counter("tiktok", 0, 120_000, 56_000_000)], [video(50_000, 2)] * 4, panel, NOW)
    assert out["reach"] == {
        "views_per_day": 25_000, "videos": 4, "response_rate_pct": 0.0, "measured_on": "2026-10-06", "rank": 2, "of": 3, "vs_size": None,  # three phrases are too few to draw the size line
        "tiktok_views": 56_000_000, "tiktok_posts": 120_000, "instagram_posts": None,
    }


# --- attention against size: what size does not explain -----------------------------------------------------------------------------


def _size_panel(n=12):
    """n phrases on the line views = searches / 10, so each has exactly the attention its size predicts."""
    searches = {f"p{i}": 10 ** (3 + i / 3) for i in range(n)}
    return {p: s / 10 for p, s in searches.items()}, searches


def test_a_phrase_on_the_line_has_the_attention_its_size_predicts_and_one_above_it_has_more():
    panel, searches = _size_panel()
    assert attention_vs_size("p5", panel, searches) == {"times": 1.0, "phrases": 12}
    panel["p5"] *= 10  # ten times the views of a topic that size
    out = attention_vs_size("p5", panel, searches)
    assert out["phrases"] == 12 and 7.0 < out["times"] < 9.5  # the line bends a little towards it, so a little under 10
    panel["p5"] /= 100  # a hundredth of the views
    assert attention_vs_size("p5", panel, searches)["times"] < 0.2  # a tenth, for the same reason


def test_the_line_is_not_drawn_from_too_few_phrases_and_nothing_is_said_without_a_size_or_a_reading():
    panel, searches = _size_panel(MIN_PANEL_FOR_SIZE_FIT - 1)
    assert attention_vs_size("p2", panel, searches) is None  # one phrase short of a fit
    panel, searches = _size_panel(MIN_PANEL_FOR_SIZE_FIT)
    assert attention_vs_size("p2", panel, searches)["phrases"] == MIN_PANEL_FOR_SIZE_FIT
    assert attention_vs_size("not tracked", panel, searches) is None
    assert attention_vs_size("p2", panel, {k: v for k, v in searches.items() if k != "p2"}) is None  # its own size is unknown
    # a phrase without a size does not count towards the 10 either
    assert attention_vs_size("p2", panel, {k: v for k, v in searches.items() if k not in ("p0", "p1")}) is None
    same_size = {p: 1000 for p in panel}
    assert attention_vs_size("p2", panel, same_size) is None  # no spread in size: no line


def test_social_reading_carries_attention_against_size_only_when_there_is_a_reading_and_a_fit():
    panel, searches = _size_panel()
    videos = [video(50_000, 2)] * 4
    reach = social_reading("p5", [], videos, {**panel, "p5": 25_000.0}, NOW, searches)["reach"]
    assert reach["vs_size"]["phrases"] == 12 and reach["vs_size"]["times"] > 0
    assert social_reading("p5", [], videos, {**panel, "p5": 25_000.0}, NOW)["reach"]["vs_size"] is None  # no sizes given
    assert social_reading("p5", [], [], panel, NOW, searches)["reach"]["vs_size"] is None  # no videos: no reading
