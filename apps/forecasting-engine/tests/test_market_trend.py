"""Google Trends market-trend score (pure maths) and the weekly refresh job
(DB-backed; the paid/unofficial fetch is faked)."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.config import settings
from app.jobs import market_trend_refresh as job
from app.market_trend import compute_market_trend
from app.product_keywords import keyword_for_product

START = date(2021, 10, 3)


def weekly(values):
    return [(START + timedelta(weeks=i), v) for i, v in enumerate(values)]


def test_flat_curve_scores_fifty_and_steady():
    result = compute_market_trend(weekly([40] * 120))
    assert result["score"] == 50.0 and result["direction"] == "steady"


def test_a_recent_surge_scores_high_and_a_collapse_low():
    surge = compute_market_trend(weekly([20] * 108 + [20, 22, 28, 35, 45, 55, 60, 62, 64, 66, 68, 70]))
    collapse = compute_market_trend(weekly([60] * 108 + [58, 50, 40, 32, 25, 20, 15, 12, 10, 9, 8, 8]))
    assert surge["score"] > 80 and surge["direction"] == "rising"
    assert collapse["score"] < 25 and collapse["direction"] == "falling"
    assert surge["metrics"]["weeks"] == 120 and surge["metrics"]["yoy"] > 0


def test_a_seasonal_peak_that_repeats_every_year_is_not_scored_like_a_new_surge():
    # interest doubles around weeks 40-52 of every year, then falls back
    seasonal = [60 if (i % 52) >= 40 else 30 for i in range(260)]
    new_surge = [30] * 248 + [60] * 12
    s, n = compute_market_trend(weekly(seasonal[-120:])), compute_market_trend(weekly(new_surge[-120:]))
    assert s["metrics"]["yoy"] == pytest.approx(0, abs=0.01)  # same weeks last year were just as high
    assert s["score"] < n["score"]


def test_curves_that_say_nothing_give_no_score():
    assert compute_market_trend(weekly([30] * 40)) is None  # under 60 weeks
    assert compute_market_trend(weekly([0] * 120)) is None  # nobody searches it
    assert compute_market_trend(weekly(([0] * 3 + [100]) * 30)) is None  # mostly zeros: noise, not a trend


def test_small_numbers_do_not_swing_the_score():
    # 2 -> 4 is +100% on paper (a score of 100); against the noise floor it is a clear but modest push
    result = compute_market_trend(weekly([2] * 116 + [4] * 4))
    assert 55 < result["score"] < 70


def test_the_search_phrase_beats_the_product_name():
    assert keyword_for_product("Nylon USB-C Cable (6ft)", {"search_query": ["USB C cable"]}) == "usb c cable"
    assert keyword_for_product("  Ceramic   Dripper ", None) == "ceramic dripper"
    assert keyword_for_product("Dripper", {"search_query": []}) == "dripper"


async def _seed(admin_conn):
    org_id = await admin_conn.fetchval("INSERT INTO organizations (name) VALUES ($1) RETURNING id", f"mt-test-{uuid.uuid4()}")
    rows = [  # (name, status, attributes) in creation order
        ("Nylon USB-C Cable (6ft)", "active", {"search_query": ["usb c cable"]}),
        ("Pour Over Dripper", "active", None),
        ("Protein powder", "watchlist", {"search_query": ["protein powder"]}),
        ("Creatine powder", "watchlist", {"search_query": ["creatine powder"]}),
    ]
    for name, status, attrs in rows:
        await admin_conn.execute(
            "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, 'manual', $3, $4::jsonb)",
            org_id, name, status, json.dumps(attrs) if attrs is not None else None)
    return org_id


async def test_weekly_job_reads_own_products_first_within_the_cap_and_keeps_good_readings(admin_conn, monkeypatch):
    keywords = ["usb c cable", "pour over dripper", "protein powder", "creatine powder"]
    org_id = await _seed(admin_conn)
    monkeypatch.setattr(settings, "market_trend_products_per_org", 3)
    calls: list[str] = []

    async def fake_fetch(keyword):
        calls.append(keyword)
        if keyword == "protein powder":
            raise RuntimeError("Google said 429")
        if keyword == "usb c cable":
            return weekly([20] * 108 + [20, 22, 28, 35, 45, 55, 60, 62, 64, 66, 68, 70]), "dataforseo", 0.011
        return weekly([40] * 120), "pytrends", 0.0

    monkeypatch.setattr(job, "fetch_weekly_interest", fake_fetch)
    try:
        first = await job.run_market_trend_refresh()
        rows = {r["keyword"]: r for r in await admin_conn.fetch(
            "SELECT * FROM keyword_market_trends WHERE keyword = ANY($1)", keywords)}
        # cap 3: both own products, then ONE market idea; creatine never asked
        assert set(rows) == {"usb c cable", "pour over dripper", "protein powder"} and "creatine powder" not in calls
        assert (rows["usb c cable"]["status"], rows["usb c cable"]["source"], rows["usb c cable"]["direction"]) == ("ok", "dataforseo", "rising")
        assert float(rows["usb c cable"]["score"]) > 80 and len(rows["usb c cable"]["series"] if isinstance(rows["usb c cable"]["series"], list) else json.loads(rows["usb c cable"]["series"])) == 120
        assert (rows["pour over dripper"]["status"], rows["pour over dripper"]["source"], float(rows["pour over dripper"]["score"])) == ("ok", "pytrends", 50.0)
        assert rows["protein powder"]["status"] == "failed" and "429" in rows["protein powder"]["error"]
        assert first["ok"] >= 2 and first["failed"] >= 1

        calls.clear()
        await job.run_market_trend_refresh()
        assert [c for c in calls if c in keywords] == []  # fresh readings and a failure under a day old: nothing asked again

        # a day and a bit later the failure is retried; a stale GOOD reading survives a failed refresh
        await admin_conn.execute("UPDATE keyword_market_trends SET fetched_at = now() - interval '2 days' WHERE keyword = 'protein powder'")
        await admin_conn.execute("UPDATE keyword_market_trends SET fetched_at = now() - interval '8 days' WHERE keyword = 'usb c cable'")

        async def fail_everything(keyword):
            calls.append(keyword)
            raise RuntimeError("provider down")

        monkeypatch.setattr(job, "fetch_weekly_interest", fail_everything)
        await job.run_market_trend_refresh()
        assert {c for c in calls if c in keywords} == {"protein powder", "usb c cable"}
        kept = await admin_conn.fetchrow("SELECT status, score FROM keyword_market_trends WHERE keyword = 'usb c cable'")
        assert kept["status"] == "ok" and float(kept["score"]) > 80
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = ANY($1)", keywords)
        await admin_conn.execute("DELETE FROM products WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM organizations WHERE id = $1", org_id)


async def test_a_curve_with_no_interest_is_recorded_as_no_data(admin_conn, monkeypatch):
    org_id = await _seed(admin_conn)
    monkeypatch.setattr(settings, "market_trend_products_per_org", 1)

    async def silent(keyword):
        return weekly([0] * 120), "dataforseo", 0.011

    monkeypatch.setattr(job, "fetch_weekly_interest", silent)
    try:
        await job.run_market_trend_refresh()
        row = await admin_conn.fetchrow("SELECT status, score, error, cost_usd FROM keyword_market_trends WHERE keyword = 'usb c cable'")
        assert (row["status"], row["score"]) == ("no_data", None) and "Too little" in row["error"] and float(row["cost_usd"]) == 0.011
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = 'usb c cable'")
        await admin_conn.execute("DELETE FROM products WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM organizations WHERE id = $1", org_id)
