"""Social attention for a product's topic on TikTok, Instagram and YouTube: two measurements, no score and no verdict.

  reach      how much attention the topic gets now: the views a day of its newest videos (the median of the five fastest from the last
             14 days, measured when they were collected, so it does not fade as the days pass), and where that ranks among the
             products we track ("4th of 19"). A rank is a measurement; it claims nothing beyond "more attention than those below it".
  vs_size    how the reach compares with what a topic of that SIZE usually gets ("5.8 times"): the phrase's views a day against the straight
             line through log(views a day) and log(monthly searches) fitted across the tracked phrases. Size is what reach mostly measures
             (below), so this is the part of the attention that size does not explain. Shown only when 10+ tracked phrases have both.
  momentum   how fast the topic is growing: the weekly change in a hashtag's total posts between two counts at least five days
             apart (the most recent such pair), per platform, as a number. With one count there is nothing to measure yet: it says
             when the second count is due.

Why not a score and labels like "taking off": measured on production (docs/THRESHOLD_EVIDENCE.md), the views a day of recent videos
tracks how big a topic is (rank correlation +0.73 with monthly searches, p=0.001) and not whether it is rising (+0.08 with Google's
4-week momentum, p=0.75). A big, steady topic would be called "taking off". Verbal labels for momentum wait until a reading has been
checked against what happened 28 days later (30+ readings, positive correlation, p below 0.05).

Pure functions on plain values (no database), tested in tests/test_virality.py. The constants below are limits on what counts as a
usable measurement, not judgements about products; each is listed in docs/THRESHOLD_EVIDENCE.md as not yet measured.
"""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta, timezone

MIN_DAYS_APART = 5  # two counts closer than this say nothing: Instagram's counts are rounded to 10 posts
COUNT_EVERY_DAYS = 6  # the ingestion engine counts a hashtag again this many days after its last count (social_counters_refresh_days)
MIN_PANEL_FOR_SIZE_FIT = 10  # a line has two parameters: fewer phrases than this (5 a parameter) is not a fit worth comparing against
MIN_VIDEOS = 3  # fewer usable videos than this give no reading
VIDEO_WINDOW_DAYS = 14  # a video older than this, when collected, is not "recent"
MIN_VIDEO_AGE_DAYS = 0.25  # a video a few hours old has had no time: its views a day would be wild
TOP_VIDEOS = 5  # the median of the fastest few: a topic with something popping, not all of it
BATCH_HOURS = 36  # videos collected within this of a phrase's newest collection are one sample (a pull takes minutes)


def weekly_growth_pct(snapshots: list[tuple[date, int]]) -> float | None:
    """Weekly growth in percent between the newest count and the most recent one at least MIN_DAYS_APART days before it (so the latest
    stretch, not the whole history: a tag that grew for months and stopped last week reads as stopped). None with fewer than two
    counts, with no earlier count far enough back, or when the earlier one is empty. `snapshots` is [(date, total)]."""
    points = sorted((d, v) for d, v in snapshots if v is not None and v > 0)
    if len(points) < 2:
        return None
    d1, v1 = points[-1]
    earlier = [(d, v) for d, v in points[:-1] if (d1 - d).days >= MIN_DAYS_APART]
    if not earlier:
        return None
    d0, v0 = earlier[-1]
    return ((v1 / v0) ** (7 / (d1 - d0).days) - 1) * 100


def velocity(videos: list[dict], now: datetime) -> dict | None:
    """The views a day of a phrase's recent videos as of `now` (the day they were collected): {views_per_day, videos,
    response_rate_pct, measured_at}, or None with fewer than MIN_VIDEOS usable. `videos`: [{views, likes, comments, shares,
    published_at}]. The response rate (likes, comments and shares per view) is reported, not scored."""
    rates, responses = [], []
    for v in videos:
        views, published = v.get("views"), v.get("published_at")
        if not views or views <= 0 or published is None:
            continue
        age = (now - published).total_seconds() / 86400
        if age < MIN_VIDEO_AGE_DAYS or age > VIDEO_WINDOW_DAYS:
            continue
        rates.append(views / age)
        responses.append(sum(v.get(k) or 0 for k in ("likes", "comments", "shares")) / views)
    if len(rates) < MIN_VIDEOS:
        return None
    return {
        "views_per_day": round(statistics.median(sorted(rates, reverse=True)[:TOP_VIDEOS])),
        "videos": len(rates),
        "response_rate_pct": round(statistics.median(responses) * 100, 1),
        "measured_at": now.isoformat(),
    }


def rank_in_panel(phrase: str, value: float, panel: dict[str, float]) -> tuple[int, int]:
    """(rank, of): 1 is the highest views a day among the phrases we track; ties share a rank. The phrase counts in `of` whether or
    not it is in the panel."""
    higher = sum(1 for other, v in panel.items() if other != phrase and v > value)
    return higher + 1, len(set(panel) | {phrase})


def attention_vs_size(phrase: str, panel: dict[str, float], searches: dict[str, int]) -> dict | None:
    """{times, phrases}: the phrase's views a day divided by what its monthly searches predict, from the line through log10(views a day)
    against log10(monthly searches) over the tracked phrases that have both. 1.0 is as much attention as its size usually gets, 5.8 is 5.8
    times more. None when the phrase has no reading or searches, fewer than MIN_PANEL_FOR_SIZE_FIT phrases have both, or all have the same size."""
    points = {p: (math.log10(v), math.log10(searches[p])) for p, v in panel.items() if v and v > 0 and searches.get(p)}
    if phrase not in points or len(points) < MIN_PANEL_FOR_SIZE_FIT:
        return None
    ys, xs = [y for y, _ in points.values()], [x for _, x in points.values()]
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    spread = sum((x - mean_x) ** 2 for x in xs)
    if spread == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / spread
    y, x = points[phrase]
    return {"times": round(10 ** (y - (mean_y + slope * (x - mean_x))), 1), "phrases": len(points)}


def growth_by_platform(counters: list[dict]) -> dict[str, float]:
    """{platform: weekly growth %} for the platforms with a measurable pair of counts. `counters`: [{platform, captured_on,
    posts_total}] for one hashtag."""
    by_platform: dict[str, list[tuple[date, int]]] = {}
    for c in counters:
        by_platform.setdefault(c["platform"], []).append((c["captured_on"], c.get("posts_total")))
    out = {}
    for platform, snaps in by_platform.items():
        growth = weekly_growth_pct(snaps)
        if growth is not None:
            out[platform] = round(growth, 2)
    return out


def social_reading(phrase: str, counters: list[dict], videos: list[dict], panel: dict[str, float], collected_at: datetime | None = None, searches: dict[str, int] | None = None) -> dict:
    """What we can say about one phrase's social attention.
    {reach: {views_per_day, videos, response_rate_pct, measured_on, rank, of, vs_size, tiktok_views, tiktok_posts, instagram_posts},
     momentum: {growth_pct {platform: weekly %}, primary (the platform with the biggest count, whose number resolves best),
                next_count_on (while there is one count: when growth can first be measured)}}
    `videos` are the phrase's newest collection and `collected_at` its time; `panel` is {phrase: views_per_day} for every phrase and `searches`
    {phrase: monthly searches} for the phrases that have them (for vs_size)."""
    reading = velocity(videos, collected_at or datetime.now(timezone.utc)) if videos else None
    rank = of = None
    if reading:
        rank, of = rank_in_panel(phrase, reading["views_per_day"], panel)
    latest: dict = {}
    for c in sorted(counters, key=lambda c: c["captured_on"]):
        if c.get("posts_total") is not None:
            latest[f"{c['platform']}_posts"] = c["posts_total"]
        if c["platform"] == "tiktok" and c.get("views_total") is not None:
            latest["tiktok_views"] = c["views_total"]
    growth = growth_by_platform(counters)
    primary = max(growth, key=lambda p: latest.get(f"{p}_posts") or 0) if growth else None
    next_count_on = None
    if not growth and counters:
        next_count_on = min(c["captured_on"] for c in counters) + timedelta(days=COUNT_EVERY_DAYS)
    return {
        "reach": {
            "views_per_day": reading["views_per_day"] if reading else None,
            "videos": reading["videos"] if reading else 0,
            "response_rate_pct": reading["response_rate_pct"] if reading else None,
            "measured_on": reading["measured_at"][:10] if reading else None,
            "rank": rank, "of": of if of is not None else len(panel),
            "vs_size": attention_vs_size(phrase, panel, searches or {}) if reading else None,
            "tiktok_views": latest.get("tiktok_views"), "tiktok_posts": latest.get("tiktok_posts"), "instagram_posts": latest.get("instagram_posts"),
        },
        "momentum": {
            "growth_pct": growth, "primary": primary, "next_count_on": next_count_on,  # growth is per week, newest count against one 5+ days earlier
        },
    }
