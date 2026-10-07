"""How fast a product's topic is spreading on TikTok, Instagram and YouTube: a virality score from numbers we can repeat.

Two things are measured, each from public numbers collected by the ingestion engine (Apify):
  growth    how fast a hashtag's total posts (Instagram, TikTok) have grown between two snapshots at least five days apart.
            A change between two weekly snapshots is a real figure, which a pull of top posts is not.
  velocity  how many views per day the newest videos (TikTok, YouTube, posted in the last 14 days) are getting, and whether
            people respond to them (likes, comments and shares per view).
With only one snapshot there is no growth yet: the score then rests on velocity, or says "building a baseline".

Pure functions on plain values (no database), tested in tests/test_virality.py. Every threshold is an [ASSUMPTION]: a starting
value to be tuned once a few weeks of counters exist (docs/APIFY_PROBE_2026-10.md says growth is measurable above the rounding;
the first real figures decide where "taking off" starts).
"""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta, timezone

MIN_DAYS_APART = 5  # two snapshots closer than this say nothing (counts are rounded)
COUNT_EVERY_DAYS = 6  # the ingestion engine counts a hashtag again this many days after its last count (social_counters_refresh_days)
# Weekly growth of a hashtag's total posts, in percent -> a 0-100 score (piecewise linear between the points).
GROWTH_POINTS = [(0.0, 0), (0.5, 25), (2.0, 50), (5.0, 75), (10.0, 100)]
PLATFORM_WEIGHTS = {"tiktok": 0.6, "instagram": 0.4}
# Views per day of a recent video: log scale from 500 (score ~19) to 500,000 (score 100).
VELOCITY_LOW, VELOCITY_HIGH = 2.0, 5.7  # log10 of views per day
MIN_VIDEOS = 3
VIDEO_WINDOW_DAYS = 14
MIN_VIDEO_AGE_DAYS = 0.25  # a video a few hours old has had no time: its views per day would be wild
TOP_VIDEOS = 5  # the median of the best few: a viral topic has some videos popping, not all
ENGAGEMENT_BONUS_AT = 0.10  # (likes + comments + shares) / views
ENGAGEMENT_BONUS = 10
LABELS = [(75, "taking_off", "Taking off"), (50, "heating_up", "Heating up"), (25, "steady", "Steady"), (0, "quiet", "Quiet")]


def _interpolate(points: list[tuple[float, float]], x: float) -> float:
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def weekly_growth_pct(snapshots: list[tuple[date, int]]) -> float | None:
    """Weekly growth in percent between the oldest and newest snapshot, or None when they are too close together or the
    older one is empty. `snapshots` is [(date, total)]."""
    points = sorted((d, v) for d, v in snapshots if v is not None and v > 0)
    if len(points) < 2:
        return None
    (d0, v0), (d1, v1) = points[0], points[-1]
    days = (d1 - d0).days
    if days < MIN_DAYS_APART:
        return None
    return ((v1 / v0) ** (7 / days) - 1) * 100


def growth_score(counters: list[dict]) -> tuple[float | None, dict]:
    """(0-100 or None, {platform: weekly growth %}). `counters`: [{platform, captured_on, posts_total}] for one hashtag."""
    by_platform: dict[str, list[tuple[date, int]]] = {}
    for c in counters:
        by_platform.setdefault(c["platform"], []).append((c["captured_on"], c.get("posts_total")))
    growth = {p: g for p, snaps in by_platform.items() if (g := weekly_growth_pct(snaps)) is not None}
    if not growth:
        return None, {}
    total = sum(PLATFORM_WEIGHTS.get(p, 0.3) for p in growth)
    score = sum(PLATFORM_WEIGHTS.get(p, 0.3) * _interpolate(GROWTH_POINTS, g) for p, g in growth.items()) / total
    return score, {p: round(g, 2) for p, g in growth.items()}


def velocity_score(videos: list[dict], now: datetime | None = None) -> tuple[float | None, dict]:
    """(0-100 or None, details). `videos`: [{views, likes, comments, shares, published_at}] for one phrase."""
    now = now or datetime.now(timezone.utc)
    rates, responses = [], []
    for v in videos:
        views, published = v.get("views"), v.get("published_at")
        if not views or views <= 0 or published is None:
            continue
        age = (now - published).total_seconds() / 86400
        if age < MIN_VIDEO_AGE_DAYS or age > VIDEO_WINDOW_DAYS:
            continue
        rates.append(views / age)
        interactions = sum(v.get(k) or 0 for k in ("likes", "comments", "shares"))
        responses.append(interactions / views)
    if len(rates) < MIN_VIDEOS:
        return None, {"videos": len(rates)}
    best = sorted(rates, reverse=True)[:TOP_VIDEOS]
    typical = statistics.median(best)
    score = max(0.0, min(100.0, (math.log10(typical) - VELOCITY_LOW) / (VELOCITY_HIGH - VELOCITY_LOW) * 100))
    response = statistics.median(responses)
    if response >= ENGAGEMENT_BONUS_AT:
        score = min(100.0, score + ENGAGEMENT_BONUS)
    return score, {"videos": len(rates), "views_per_day": round(typical), "response_rate_pct": round(response * 100, 1)}


def label_for(score: float) -> tuple[str, str]:
    for floor, key, text in LABELS:
        if score >= floor:
            return key, text
    return "quiet", "Quiet"


def virality(counters: list[dict], videos: list[dict], google_direction: str | None = None, now: datetime | None = None) -> dict:
    """The virality of one phrase.
    {score (0-100 or None), label (key), label_text, basis ('growth' | 'velocity' | 'both' | None),
     growth_pct {platform: weekly %}, velocity {...}, latest {platform: posts_total, tiktok_views}, agrees_with_google,
     next_count_on (the date growth can first be measured, while there is only one count)}"""
    g, growth = growth_score(counters)
    v, velocity = velocity_score(videos, now)
    parts = [x for x in (g, v) if x is not None]
    score = round(sum(parts) / len(parts)) if parts else None
    basis = "both" if g is not None and v is not None else "growth" if g is not None else "velocity" if v is not None else None
    latest: dict = {}
    for c in sorted(counters, key=lambda c: c["captured_on"]):
        if c.get("posts_total") is not None:
            latest[f"{c['platform']}_posts"] = c["posts_total"]
        if c["platform"] == "tiktok" and c.get("views_total") is not None:
            latest["tiktok_views"] = c["views_total"]
    key, text = label_for(score) if score is not None else ("building", "Building a baseline")
    agrees = None  # does social agree with Google's own reading? (a flag next to the number, not an input to it)
    if score is not None and google_direction:
        if (google_direction == "rising" and score >= 50) or (google_direction == "falling" and score < 25):
            agrees = "agree"
        elif (google_direction == "rising" and score < 25) or (google_direction == "falling" and score >= 75):
            agrees = "disagree"
    next_count_on = None  # with one count there is no growth yet: it comes with the second, a few days after the first
    if g is None and counters:
        next_count_on = min(c["captured_on"] for c in counters) + timedelta(days=COUNT_EVERY_DAYS)
    return {
        "score": score, "label": key, "label_text": text, "basis": basis, "growth_pct": growth, "velocity": velocity,
        "latest": latest, "agrees_with_google": agrees, "next_count_on": next_count_on,
    }
