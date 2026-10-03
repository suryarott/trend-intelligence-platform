"""Pilot-calibration knobs for the scoring formulas. Its own module because
both app/tasks/relevance.py and app/tasks/opportunity.py need it and they
cannot import each other (the Celery worker module imports both)."""

from app.config import settings


def calibration_value(calibration: dict | None, name: str) -> float:
    """A pilot-calibration knob from the rule version's "calibration" group
    (v3.1+). Versions without that group get the values these used to be
    hard-coded to, so v1-v3 score exactly as before."""
    defaults = {
        "velocity_reference": settings.trend_strength_velocity_reference,  # signals/day that count as full velocity
        "persistence_days": 90,  # days of history that count as fully persistent
        "max_expected_sources": settings.trend_strength_max_expected_sources,  # distinct sources that count as fully confirmed
        "signal_recency_days": 14,  # a trend's newest signal fades to 0 over this many days
    }
    return (calibration or {}).get(name, defaults[name])
