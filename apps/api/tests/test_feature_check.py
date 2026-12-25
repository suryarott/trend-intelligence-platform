"""scripts/feature_check.py: every check reads a real table and column, and the verdicts say what they mean."""

from datetime import date, timedelta

import pytest

from scripts.feature_check import CHECKS, Check, run, verdict

TODAY = date(2026, 12, 25)


@pytest.mark.parametrize("age, by_client, expected", [(3, False, "WORKING"), (4, False, "STALE"), (None, False, "NEVER"), (None, True, "UNUSED"), (4, True, "UNUSED")])
def test_a_feature_works_only_while_its_newest_result_is_fresh(age, by_client, expected):
    newest = None if age is None else TODAY - timedelta(days=age)
    assert verdict(newest, TODAY, Check("x", "t", "d", 3, by_client=by_client)) == expected


@pytest.mark.parametrize("market", ["US", "IN"])
async def test_every_check_runs_against_the_schema(market):
    results = await run(market, TODAY)
    assert [c for c, *_ in results] == [c for c in CHECKS if market in c.markets]


def test_a_feature_is_listed_once():
    assert len({c.feature for c in CHECKS}) == len(CHECKS)
