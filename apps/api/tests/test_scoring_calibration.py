"""Pilot calibration knobs (scoring_rules v3.1 "calibration" group): rule
versions without the group score exactly as before, a version with it
changes the numbers the way its values say, the AI-classification fallback
is neutral, and v3.1 ships as an inactive draft."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db import fresh_worker_session
from app.models import Trend
from app.tasks import relevance
from app.tasks.opportunity import _signal_recency_input
from app.scoring_calibration import calibration_value
from app.tasks.relevance import _commercial_intent_input, _compute_trend_strength

WEIGHTS = {"velocity": 0.30, "persistence": 0.20, "source_confirmation": 0.20,
           "commercial_intent": 0.15, "novelty": 0.10, "volatility_penalty": -0.15}


def test_calibration_defaults_are_todays_values():
    assert [calibration_value(None, k) for k in ("velocity_reference", "persistence_days", "max_expected_sources", "signal_recency_days")] == [5.0, 90, 5, 14]
    assert calibration_value({}, "max_expected_sources") == 5  # versions without the group
    assert calibration_value({"max_expected_sources": 3}, "max_expected_sources") == 3


async def test_source_denominator_5_to_3_adds_8_strength_points(make_trend):
    # Three distinct sources: 3/5 = 0.6 of the 20-point source-confirmation weight, vs 3/3 = 1.0.
    trend_id = await make_trend(source_count=3, novelty_score=0.0)  # novelty cached, so no AI call
    async with fresh_worker_session() as db:
        trend = await db.get(Trend, trend_id)
        before = await _compute_trend_strength(db, trend, WEIGHTS)
        after = await _compute_trend_strength(db, trend, WEIGHTS, {"max_expected_sources": 3})
    assert after - before == pytest.approx(8.0)


async def test_recency_window_14_vs_21_days(admin_conn, make_trend):
    trend_id = await make_trend()
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, trend_id, ingested_at) VALUES ('test', $1, 'x', $2, $3)",
        f"test-{uuid.uuid4()}", trend_id, datetime.now(timezone.utc) - timedelta(days=6, hours=1),
    )
    async with fresh_worker_session() as db:
        trend = await db.get(Trend, trend_id)
        assert await _signal_recency_input(db, trend) == pytest.approx(1 - 6 / 14)
        assert await _signal_recency_input(db, trend, {"signal_recency_days": 21}) == pytest.approx(1 - 6 / 21)


async def test_commercial_intent_is_neutral_when_the_ai_fails(admin_conn, make_trend, monkeypatch):
    def broken_llm():
        raise RuntimeError("no model available")

    monkeypatch.setattr(relevance, "get_llm_client", broken_llm)
    trend_id = await make_trend()
    for _ in range(3):
        await admin_conn.execute(
            "INSERT INTO raw_signals (source, external_id, raw_text, trend_id) VALUES ('test', $1, 'x', $2)",
            f"test-{uuid.uuid4()}", trend_id,
        )
    async with fresh_worker_session() as db:
        trend = await db.get(Trend, trend_id)
        assert await _commercial_intent_input(db, trend) == 0.5  # unknown, not "no buying intent"
    # Known classifications still give the real share.
    await admin_conn.execute("UPDATE raw_signals SET has_purchase_intent = (random() < 2) WHERE trend_id = $1", trend_id)
    await admin_conn.execute(
        "UPDATE raw_signals SET has_purchase_intent = false WHERE id = (SELECT id FROM raw_signals WHERE trend_id = $1 LIMIT 1)", trend_id
    )
    async with fresh_worker_session() as db:
        trend = await db.get(Trend, trend_id)
        assert await _commercial_intent_input(db, trend) == pytest.approx(2 / 3)


async def test_v3_1_is_an_inactive_draft_that_only_adds_calibration_and_lead_time_awareness(admin_conn):
    rows = {r["version"]: r for r in await admin_conn.fetch("SELECT version, active, params_json FROM scoring_rules WHERE version IN ('v3', 'v3.1')")}
    v3, v31 = (json.loads(rows[v]["params_json"]) if isinstance(rows[v]["params_json"], str) else rows[v]["params_json"] for v in ("v3", "v3.1"))
    assert rows["v3.1"]["active"] is False
    assert "calibration" not in v3
    assert v31.pop("calibration") == {"velocity_reference": 5, "persistence_days": 90, "max_expected_sources": 3, "signal_recency_days": 21}
    assert v31["purchase_recommendation"].pop("lead_time_aware") is True
    assert v31["purchase_recommendation"].pop("prefer_sales_rate") is True  # restock from real sales, not only the typed rate (0056)
    assert "prefer_sales_rate" not in v3["purchase_recommendation"]
    assert v31["purchase_recommendation"].pop("market_trend") == {"weight": 0.5, "min_multiplier": 0.8, "max_multiplier": 1.5, "max_age_days": 21}
    assert v31["opportunity"].pop("market_trend_weight") == 0.2  # Google Trends in scoring: v3 has neither
    assert "market_trend_weight" not in v3["opportunity"] and "market_trend" not in v3["purchase_recommendation"]
    assert "lead_time_aware" not in v3["purchase_recommendation"]  # v3 keeps the original quantity maths
    assert v31 == v3
