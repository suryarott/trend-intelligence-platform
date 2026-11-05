"""Amazon reviews for "what buyers say" (docs/SENTIMENT_PLAN.md): parsing, the Actor runs (faked), and the daily task's stops."""

import asyncio
from datetime import date, timedelta

import pytest

from app import tasks
from app.config import MARKETS, settings
from app.connectors import amazon_reviews as ar
from app.connectors.apify_social import ApifyBudgetReached, RunOutcome


def item(review_id="R1", stars="5.0 out of 5 stars", body="Great bed, my dog loves it", title="Love it", day="Reviewed in the United States on September 22, 2026"):
    return {"reviewId": review_id, "rating": stars, "text": body, "title": title, "date": day}  # the shape axesso_data/amazon-reviews-scraper returns


# --- parsing ---------------------------------------------------------------------------------------------------------------------


def test_a_review_becomes_a_row_with_whitespace_cleaned_and_the_date_parsed():
    (row,) = ar.parse_reviews([item(body="  Great   bed,\nmy dog loves it ", title=" Love   it ")], "dog bed", "B0759JPRKY")
    assert row == {"phrase": "dog bed", "asin": "B0759JPRKY", "review_id": "R1", "rating": 5, "title": "Love it", "body": "Great bed, my dog loves it", "reviewed_on": date(2026, 9, 22)}


def test_a_review_with_nothing_to_count_is_skipped_and_so_is_a_repeat():
    items = [
        item("A"), item("A", body="same id again"),  # a repeat
        item("B", body="   "), item("C", stars=0), item("D", stars=6), item("E", stars="n/a"), item("", body="no id"),  # nothing usable
        "not a dict", None, item("F", stars=4.4, title=None, day="soon"),
    ]
    rows = ar.parse_reviews(items, "p", "ASIN")
    assert [r["review_id"] for r in rows] == ["A", "F"]
    assert rows[1]["rating"] == 4 and rows[1]["title"] is None and rows[1]["reviewed_on"] is None  # a stars figure is rounded; a bad date is not an error


def test_a_long_review_is_cut_to_the_limit():
    (row,) = ar.parse_reviews([item(body="x" * (ar.MAX_BODY + 500))], "p", "ASIN")
    assert len(row["body"]) == ar.MAX_BODY


def test_the_run_asks_for_the_most_recent_reviews_of_one_listing():
    (one,) = ar.review_input("B0759JPRKY", 40)["input"]
    assert (one["asin"], one["domainCode"], one["sortBy"], one["maxPages"]) == ("B0759JPRKY", "com", "recent", 4)  # 10 reviews a page
    assert ar.review_input("B0759JPRKY", 25)["input"][0]["maxPages"] == 3


def test_the_india_copy_reads_amazon_in_and_its_dates(monkeypatch):
    monkeypatch.setattr(ar, "MARKET", MARKETS["IN"])
    assert ar.review_input("B09PVFJ2P4", 40)["input"][0]["domainCode"] == "in"
    (row,) = ar.parse_reviews([item(day="Reviewed in India on 28 October 2026")], "canvas sneakers", "B09PVFJ2P4")
    assert row["reviewed_on"] == date(2026, 10, 28) and row["rating"] == 5


# --- the runs --------------------------------------------------------------------------------------------------------------------


class FakeApify:
    """Stands in for the Actor runner, the budget check and the cost read; remembers every call."""

    def __init__(self, monkeypatch, outcomes, budget_error=None):
        self.runs = []
        outer = self
        monkeypatch.setattr(settings, "amazon_reviews_per_phrase", 40)
        monkeypatch.setattr(settings, "amazon_reviews_timeout_seconds", 150)

        async def run_actor(client, actor_id, run_input, max_items, timeout_seconds):
            asin = run_input["input"][0]["asin"]
            outer.runs.append((actor_id, asin, max_items, timeout_seconds))
            outcome = outcomes[asin]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        async def check(client):
            if budget_error:
                raise budget_error

        async def read(client, url, params=None):
            return {"data": {"usageTotalUsd": 0.2}}

        async def no_sleep(_):
            return None

        monkeypatch.setattr(ar, "_run_actor", run_actor)
        monkeypatch.setattr(ar, "check_monthly_budget", check)
        monkeypatch.setattr(ar, "_read", read)
        monkeypatch.setattr(ar.asyncio, "sleep", no_sleep)


def outcome(items, problem=None, run_id="run"):
    return RunOutcome(run_id=run_id, items=items, cost_usd=0.2, problem=problem)


def test_each_phrase_gets_its_own_short_capped_run_and_a_run_that_timed_out_after_delivering_is_kept(monkeypatch):
    fake = FakeApify(monkeypatch, {
        "A1": outcome([item("a1"), item("a2")], run_id="r1"),
        "B2": outcome([item("b1")], problem="run TIMED-OUT: Crawled 8/9 pages", run_id="r2"),  # the Actor kept crawling; its reviews are already paid for
    })
    result = asyncio.run(ar.fetch_reviews([("dog bed", "A1"), ("yoga mat", "B2")]))
    assert sorted(fake.runs) == [(ar.ACTOR, "A1", 40, 150), (ar.ACTOR, "B2", 40, 150)]  # the item cap and the short timeout reach the runner
    assert [(r["phrase"], r["review_id"]) for r in result.rows] == [("dog bed", "a1"), ("dog bed", "a2"), ("yoga mat", "b1")]
    assert result.failed == [] and result.cost_usd == pytest.approx(0.4)
    assert not hasattr(ar, "archive")  # the review text is not copied to S3: the rules allow a snippet, not full third-party text


def test_one_failed_run_or_a_run_with_no_usable_reviews_is_reported_and_does_not_stop_the_others(monkeypatch):
    FakeApify(monkeypatch, {
        "A1": RuntimeError("Apify 402: not enough credit"),
        "B2": outcome([item("x", body="")], problem="run FAILED: blocked", run_id="r2"),
        "C3": outcome([item("c1")], run_id="r3"),
    })
    result = asyncio.run(ar.fetch_reviews([("one", "A1"), ("two", "B2"), ("three", "C3")]))
    assert [r["review_id"] for r in result.rows] == ["c1"]
    assert result.failed == ["one: Apify 402: not enough credit", "two: no usable reviews for B2 (run FAILED: blocked)"]


def test_the_apify_monthly_budget_stops_the_runs_before_any_starts(monkeypatch):
    fake = FakeApify(monkeypatch, {"A1": outcome([item()])}, budget_error=ApifyBudgetReached("Apify budget reached: $18.10 used this month of $18.00"))
    with pytest.raises(ApifyBudgetReached):
        asyncio.run(ar.fetch_reviews([("dog bed", "A1")]))
    assert fake.runs == []


# --- the daily task --------------------------------------------------------------------------------------------------------------


class Stub:
    def __init__(self, monkeypatch, phrases, candidates, switch=True, budget=True, fetch_error=None):
        self.asked, self.reserved, self.queued, self.candidate_args = [], [], [], []
        monkeypatch.setattr(settings, "amazon_reviews_enabled", True)
        monkeypatch.setattr(settings, "apify_api_token", "token")
        monkeypatch.setattr(settings, "amazon_reviews_per_phrase", 40)
        monkeypatch.setattr(settings, "amazon_reviews_max_phrases_per_run", 5)
        monkeypatch.setattr(settings, "amazon_reviews_refresh_days", 30)
        monkeypatch.setattr(settings, "amazon_reviews_min_listing_reviews", 100)
        outer = self

        async def seeds():
            return phrases

        async def cands(ps, today, refresh_days, min_reviews):
            outer.candidate_args.append((list(ps), refresh_days, min_reviews))
            return candidates

        async def on(name):
            assert name == "amazon_reviews"
            return switch

        async def reserve(source, limit, period="month", cost=1):
            outer.reserved.append((source, limit, period, cost))
            return budget

        async def insert(rows):
            outer.queued.extend(rows)
            return len(rows)

        async def fetch(due, today=None):
            outer.asked.append(list(due))
            if fetch_error:
                raise fetch_error
            return ar.ReviewResult(rows=[{"phrase": p, "asin": a, "review_id": "r"} for p, a in due], failed=["x: nothing"], cost_usd=0.4)

        monkeypatch.setattr(tasks, "client_seed_keywords", seeds)
        monkeypatch.setattr(tasks, "amazon_review_candidates", cands)
        monkeypatch.setattr(tasks, "switch_is_on", on)
        monkeypatch.setattr(tasks, "try_reserve", reserve)
        monkeypatch.setattr(tasks, "insert_review_samples", insert)
        monkeypatch.setattr(ar, "fetch_reviews", fetch)


def test_the_task_reads_the_due_phrases_reserves_their_reviews_from_the_daily_budget_and_queues_what_came_back(monkeypatch):
    stub = Stub(monkeypatch, ["dog bed", "yoga mat", "kettle"], [("dog bed", "A1"), ("kettle", "K1")])
    out = asyncio.run(tasks._run_amazon_reviews())
    assert stub.candidate_args == [(["dog bed", "yoga mat", "kettle"], 30, 100)]
    assert stub.asked == [[("dog bed", "A1"), ("kettle", "K1")]]
    assert stub.reserved == [("apify_amazon_reviews", settings.amazon_reviews_daily_budget, "day", 80)]  # 2 phrases x 40 reviews
    assert out == {"phrases": 3, "due": 2, "queued": 2, "failed": ["x: nothing"], "cost_usd": 0.4} and len(stub.queued) == 2


def test_a_run_is_capped_and_nothing_due_means_no_paid_call(monkeypatch):
    stub = Stub(monkeypatch, list("abcdefgh"), [(c, f"A{c}") for c in "abcdefgh"])
    asyncio.run(tasks._run_amazon_reviews())
    assert len(stub.asked[0]) == 5 and stub.reserved[0][3] == 200  # the first five; the daily budget is claimed for 5 x 40
    stub = Stub(monkeypatch, ["a"], [])
    assert asyncio.run(tasks._run_amazon_reviews()) == {"phrases": 1, "due": 0} and stub.asked == [] and stub.reserved == []
    stub = Stub(monkeypatch, [], [])
    assert asyncio.run(tasks._run_amazon_reviews()) == {"phrases": 0}


@pytest.mark.parametrize("what", ["env off", "no token", "admin switch off", "budget used up", "apify monthly budget"])
def test_the_task_buys_nothing_when_it_is_off_or_out_of_budget_and_only_says_why_when_that_is_a_problem(monkeypatch, what):
    stub = Stub(
        monkeypatch, ["a"], [("a", "A1")], switch=what != "admin switch off", budget=what != "budget used up",
        fetch_error=ApifyBudgetReached("Apify budget reached: $18.10 used this month of $18.00") if what == "apify monthly budget" else None,
    )
    if what == "env off":
        monkeypatch.setattr(settings, "amazon_reviews_enabled", False)
    if what == "no token":
        monkeypatch.setattr(settings, "apify_api_token", "")
    out = asyncio.run(tasks._run_amazon_reviews())
    assert out["skipped_disabled"] is True and stub.queued == []
    if what in ("env off", "admin switch off"):
        assert "reason" not in out  # switched off on purpose (or not yet turned on): nobody is alerted
    else:
        assert out["reason"]  # a missing key or a used-up budget is reported, and the batch alerts pick it up
    if what in ("env off", "no token", "admin switch off"):
        assert stub.asked == [] and stub.reserved == []
    if what == "budget used up":
        assert stub.asked == []  # the daily budget stops it before any run
