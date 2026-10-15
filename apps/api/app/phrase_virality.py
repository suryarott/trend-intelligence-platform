"""Virality of a search phrase: the same formula as a trend's strength (app/tasks/relevance.py, §18), worked out from the phrase's own
signals (raw_signals where query = the phrase: Google rising searches, DataForSEO keywords, and the TikTok, Instagram, YouTube ... posts
found for it), so the market upside list scores virality the way the rest of the product scores trends.

  velocity             signals a day over the last 7 days, 5 a day = full strength (calibration velocity_reference)          30%
  persistence          days since the phrase's first signal / 90 (calibration persistence_days)                              20%
  source_confirmation  distinct source families reporting it / 3: Google Trends, DataForSEO, Apify (the ingestion trio)       20%
  commercial_intent    share of its signals the AI labels as buying language (each answer kept on the signal)                15%
  novelty              the AI's score of how new the idea is to the market (kept 30 days)                                    10%
  volatility_penalty   week-to-week variation of its signal count over 8 weeks (std / mean), subtracted                     -15%

score = 100 x clamp(sum of weight x input, 0, 1); the weights are the active scoring rules' trend_strength group (Admin -> Scoring Rules),
so a change there moves both. Unknown intent or novelty counts as 0.5 (neutral), as in the trend score.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta

SOURCE_FAMILIES = 3  # Google Trends, DataForSEO, Apify
VOLATILITY_WEEKS = 8
NOVELTY_DAYS = 30


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def source_family(source: str) -> str | None:
    if source == "google_trends":
        return "google_trends"
    if source.startswith("dataforseo"):
        return "dataforseo"
    if source.startswith("apify_"):
        return "apify"
    return None


def velocity(seen: list[datetime], now: datetime, reference: float) -> float:
    recent = sum(1 for t in seen if t >= now - timedelta(days=7))
    return clamp01(recent / 7 / reference)


def persistence(seen: list[datetime], now: datetime, days: float) -> float:
    return clamp01((now - min(seen)).days / days) if seen else 0.0


def source_confirmation(sources: list[str]) -> float:
    return clamp01(len({f for s in sources if (f := source_family(s))}) / SOURCE_FAMILIES)


def volatility(seen: list[datetime], now: datetime) -> float:
    """std / mean of the signal count of each of the last VOLATILITY_WEEKS weeks (weeks with none count as 0, from its first signal on);
    0 with under two weeks of history."""
    if not seen:
        return 0.0
    first_week = min(VOLATILITY_WEEKS - 1, (now - min(seen)).days // 7)
    if first_week < 1:
        return 0.0
    counts = [0] * (first_week + 1)
    for t in seen:
        week = (now - t).days // 7
        if 0 <= week <= first_week:
            counts[week] += 1
    mean = statistics.fmean(counts)
    return clamp01(statistics.pstdev(counts) / mean) if mean else 0.0


def score(inputs: dict[str, float], weights: dict[str, float]) -> float:
    return round(100 * clamp01(sum(weights[name] * inputs[name] for name in INPUTS)), 1)


INPUTS = ("velocity", "persistence", "source_confirmation", "commercial_intent", "novelty", "volatility_penalty")


def novelty_is_fresh(scored_at: datetime | None, now: datetime) -> bool:
    return scored_at is not None and now - scored_at < timedelta(days=NOVELTY_DAYS)
