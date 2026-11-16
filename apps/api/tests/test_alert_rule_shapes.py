"""Alert rules as the Alert Rules screen saves them: {"metric": "opportunity", "operator": ">=", "threshold": 70} with an
optional "category", plus the older {"min_opportunity": 70} shape. Until 2026-10-06 the screen saved a shape the evaluator
never read, so a rule made there could never fire."""

import json

import pytest

from app.tasks.alerts import _evaluate_org, _rule_matches


@pytest.mark.parametrize("rule,score,expected", [
    ({"metric": "opportunity", "operator": ">=", "threshold": 70}, 70, True),
    ({"metric": "opportunity", "operator": ">=", "threshold": 70}, 69.9, False),
    ({"metric": "opportunity", "operator": ">", "threshold": 70}, 70, False),
    ({"metric": "opportunity", "threshold": 70}, 70.5, True),  # the operator defaults to ">"
    ({"metric": "opportunity", "operator": ">=", "threshold": 70}, None, False),  # not scored yet
    ({"min_opportunity": 70}, 70, True),  # the older screen's shape: "at least"
    ({"min_opportunity": 70}, 60, False),
    ({"metric": "demand_event"}, 99, False),  # demand events are delivered by their own job, never by opportunities
    ({"metric": "nonsense"}, 99, False),
    ({}, 99, False),
])
def test_which_opportunity_scores_a_rule_fires_on(rule, score, expected):
    assert _rule_matches(rule, "ACT_NOW", score) is expected


def test_a_threshold_saved_as_text_still_works_and_a_nonsense_one_never_fires_or_raises():
    assert _rule_matches({"metric": "opportunity", "operator": ">=", "threshold": "80"}, "TEST", 85) is True
    for bad in ("high", [80], {"x": 1}):
        assert _rule_matches({"metric": "opportunity", "operator": ">", "threshold": bad}, "TEST", 85) is False


def test_an_action_rule_fires_on_that_action_only():
    assert _rule_matches({"metric": "action", "equals": "ACT_NOW"}, "ACT_NOW", 10) is True
    assert _rule_matches({"metric": "action", "equals": "ACT_NOW"}, "TEST", 90) is False


def test_a_category_narrows_any_rule_to_trends_in_that_category_ignoring_case_and_spaces():
    rule = {"metric": "opportunity", "operator": ">=", "threshold": 50, "category": " Wellness "}
    assert _rule_matches(rule, "TEST", 80, ["fitness", "wellness"]) is True
    assert _rule_matches(rule, "TEST", 80, ["apparel"]) is False
    assert _rule_matches(rule, "TEST", 80, None) is False  # a trend with no category cannot match a category rule
    assert _rule_matches({"min_opportunity": 50, "category": "wellness"}, "TEST", 80, ["Wellness"]) is True


async def test_a_rule_saved_by_the_screen_fires_and_appears_in_the_alert_history(admin_conn, make_org, make_trend):
    org = await make_org()
    wellness = await make_trend("Cold plunge tubs", category=["wellness"])
    apparel = await make_trend("Linen shirts", category=["apparel"])
    for trend, score in ((wellness, 82.0), (apparel, 90.0)):
        score_id = await admin_conn.fetchval(
            "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, scoring_rules_version, computed_at) "
            "VALUES ($1, $2, 50, 50, $3, 'v1', now()) RETURNING id", trend, org, score)
        await admin_conn.execute("INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action) VALUES ($1, $2, $3, 'ACT_NOW')", score_id, org, trend)
    new_shape = await admin_conn.fetchval(
        "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url, active) VALUES ($1, 'wellness', $2::jsonb, 'webhook', NULL, true) RETURNING id",
        org, json.dumps({"metric": "opportunity", "operator": ">=", "threshold": 70, "category": "wellness"}))
    old_shape = await admin_conn.fetchval(
        "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url, active) VALUES ($1, 'older', $2::jsonb, 'webhook', NULL, true) RETURNING id",
        org, json.dumps({"min_opportunity": 85}))
    result = await _evaluate_org(str(org))
    assert result["dispatched"] == 2
    rows = await admin_conn.fetch("SELECT alert_rule_id, message FROM alert_history WHERE organization_id = $1", org)
    by_rule = {r["alert_rule_id"]: r["message"] for r in rows}
    assert "Cold plunge tubs" in by_rule[new_shape] and "Linen shirts" not in by_rule[new_shape]  # the category filter held
    assert "Linen shirts" in by_rule[old_shape]  # 90 >= 85; the 82 did not reach it
