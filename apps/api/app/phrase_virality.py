"""Virality of a search phrase: the same formula as a trend's strength (app/tasks/relevance.py, §18), worked out from the phrase's own
signals (raw_signals where query = the phrase: Google rising searches, DataForSEO keywords, and the TikTok, Instagram, YouTube ... posts
found for it), so the market upside list scores virality the way the rest of the product scores trends.

  velocity             the fastest weekly growth the platforms themselves count: posts under the phrase's hashtag (TikTok,
                       Instagram) or Google's weekly interest (its 4-week change / 4); +10% a week = full strength             30%
  persistence          days since the phrase's first signal / 90 (calibration persistence_days)                              20%
  source_confirmation  distinct source families reporting it / 3: Google Trends, DataForSEO, Apify (the ingestion trio)       20%
  commercial_intent    share of its signals the AI labels as buying language (each answer kept on the signal)                15%
  novelty              the AI's score of how new the idea is to the market (kept 30 days)                                    10%
  volatility_penalty   how much Google's weekly interest swings over the last 8 weeks (std / mean), subtracted               -15%

Velocity and volatility were first read from how many signals our collectors fetched; that measured our fetching (capped, in batches)
as much as the market, so they now come from the platforms' own counts (owner, 2026-10-14). The other four still come from the signals.

score = 100 x clamp(sum of weight x input / sum of the positive weights, 0, 1): a phrase at full strength on every positive input and no
volatility scores 100 (the weights add up to 0.95 on the positive side, which capped the plain sum at 95). The weights are the active
scoring rules' trend_strength group (Admin -> Scoring Rules). Unknown intent or novelty counts as 0.5 (neutral), as in the trend score.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta

SOURCE_FAMILIES = 3  # Google Trends, DataForSEO, Apify
FULL_WEEKLY_GROWTH = 10.0  # % a week that counts as full velocity [assumption: a count growing 10% a week doubles in about 7 weeks]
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


def velocity(weekly_growth_pct: dict[str, float]) -> tuple[float, str]:
    """(0-1, basis) from {count name: % a week}: the fastest growth; nothing counted yet = 0."""
    if not weekly_growth_pct:
        return 0.0, "no platform count yet"
    name, pct = max(weekly_growth_pct.items(), key=lambda kv: kv[1])
    return clamp01(pct / FULL_WEEKLY_GROWTH), f"{name} {pct:+.1f}% a week"


def persistence(seen: list[datetime], now: datetime, days: float) -> float:
    return clamp01((now - min(seen)).days / days) if seen else 0.0


def source_confirmation(sources: list[str]) -> float:
    return clamp01(len({f for s in sources if (f := source_family(s))}) / SOURCE_FAMILIES)


def volatility(weekly_interest: list[float]) -> tuple[float, str]:
    """(0-1, basis): std / mean of the last VOLATILITY_WEEKS weekly values of Google's interest; under two weeks = 0."""
    recent = [float(v) for v in weekly_interest[-VOLATILITY_WEEKS:] if v is not None]
    if len(recent) < 2:
        return 0.0, "no Google weekly interest yet"
    mean = statistics.fmean(recent)
    value = clamp01(statistics.pstdev(recent) / mean) if mean else 0.0
    return value, f"Google weekly interest over {len(recent)} weeks swings {value:.0%} around its average"


def score(inputs: dict[str, float], weights: dict[str, float]) -> float:
    top = sum(w for w in (weights[name] for name in INPUTS) if w > 0)
    return round(100 * clamp01(sum(weights[name] * inputs[name] for name in INPUTS) / top), 1) if top else 0.0


INPUTS = ("velocity", "persistence", "source_confirmation", "commercial_intent", "novelty", "volatility_penalty")


def novelty_is_fresh(scored_at: datetime | None, now: datetime) -> bool:
    return scored_at is not None and now - scored_at < timedelta(days=NOVELTY_DAYS)
