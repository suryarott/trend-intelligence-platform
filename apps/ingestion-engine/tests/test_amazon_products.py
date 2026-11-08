"""Amazon snapshots (app/connectors/amazon_products.py and the daily task): the response is read into one row per ASIN, searches are posted
and collected with their real cost, a phrase that fails is reported and does not stop the others, and the task takes only phrases that are
due, only when it is switched on, and stops at its budgets."""

import asyncio
from datetime import date, timedelta

import httpx
import pytest

from app import tasks
from app.config import settings
from app.connectors import amazon_products as ap

DAY = date(2026, 10, 7)


def item(asin, rank, **over):
    base = {"type": "amazon_serp", "data_asin": asin, "rank_absolute": rank, "title": f"Listing {asin}", "price_from": 19.99,
            "rating": {"value": 4.6, "votes_count": 552}, "bought_past_month": 10000, "is_best_seller": False, "is_amazon_choice": False}
    return {**base, **over}


def test_the_response_becomes_one_row_per_asin_with_the_best_rank_and_organic_listings_only():
    rows = ap.parse_listings("resistance bands", DAY, [
        item("B000000001", 3), item("B000000002", 1, bought_past_month=None, rating=None, is_best_seller=True), item("B000000001", 2),  # B1 repeats: rank 2 is kept
        {"type": "amazon_paid", "data_asin": "B000000003", "rank_absolute": 4},  # not an organic listing
        item(None, 5),  # no ASIN
        item("../etc/passwd", 6),  # not an ASIN: it would end up in a link
    ])
    assert [(r["asin"], r["rank"]) for r in rows] == [("B000000002", 1), ("B000000001", 2)]
    b1 = rows[1]
    assert (b1["phrase"], b1["captured_on"], b1["price"], b1["rating"], b1["reviews"], b1["bought_past_month"]) == ("resistance bands", DAY, 19.99, 4.6, 552, 10000)
    b2 = rows[0]
    assert (b2["rating"], b2["reviews"], b2["bought_past_month"], b2["best_seller"]) == (None, None, None, True)  # missing fields stay empty


def test_the_organic_place_is_kept_apart_from_the_page_place_that_counts_sponsored_slots():
    rows = ap.parse_listings("jhumka earrings", DAY, [
        {"type": "amazon_paid", "data_asin": "B000000009", "rank_absolute": 1, "rank_group": 1},  # an ad on top
        item("B000000001", 2, rank_group=1), item("B000000002", 4, rank_group=2),
        item("B000000003", 5),  # an older response without rank_group: organic place unknown
    ])
    assert [(r["asin"], r["rank"], r["organic_rank"]) for r in rows] == [("B000000001", 2, 1), ("B000000002", 4, 2), ("B000000003", 5, None)]


async def _zero():
    return 0


def test_sponsored_listings_are_kept_apart_with_their_best_page_place():
    items = [
        {"type": "amazon_paid", "data_asin": "B000000009", "rank_absolute": 21, "rank_group": 1},
        {"type": "amazon_paid", "data_asin": "B000000009", "rank_absolute": 60, "rank_group": 2},  # the same ad again lower down
        {"type": "amazon_paid", "data_asin": "B000000008", "rank_absolute": 3, "rank_group": 3},
        {"type": "amazon_paid", "data_asin": "not-asin", "rank_absolute": 4},
        item("B000000001", 1, rank_group=1),  # organic: not a sponsored row
    ]
    assert [(r["asin"], r["page_rank"]) for r in ap.parse_sponsored("dog bed", DAY, items)] == [("B000000008", 3), ("B000000009", 21)]
    assert [r["asin"] for r in ap.parse_listings("dog bed", DAY, items)] == ["B000000001"]  # and the organic rows hold no ad


def test_amazons_related_searches_are_kept_in_order_once_each_and_never_the_phrase_itself():
    items = [
        {"type": "related_searches", "items": [{"title": "Band Ring for Women"}, {"title": "band  ring for women"}, {"title": "band ring"},
                                               {"title": ""}, "junk", {"title": "x" * 150}]},
        {"type": "related_searches", "items": [{"title": "Silver Band Ring"}]},
        item("B000000001", 1),
    ]
    rows = ap.parse_related("band ring", DAY, items)
    assert [(r["related"], r["position"]) for r in rows] == [("band ring for women", 0), ("x" * 100, 1), ("silver band ring", 2)]
    assert rows[0]["phrase"] == "band ring" and rows[0]["captured_on"] == DAY


def test_amazon_deal_labels_are_kept_tidied_and_capped():
    rows = ap.parse_listings("standing desk", DAY, [
        item("B000000001", 1, special_offers=["You pay $109.99  with coupon (some sizes/colors)", "Save 7%", "Save 7%", "", 5, "Exclusive Prime price", "Fourth"]),
        item("B000000002", 2, special_offers=None),
    ])
    assert rows[0]["special_offers"] == ["You pay $109.99 with coupon (some sizes/colors)", "Save 7%", "Exclusive Prime price"]
    assert rows[1]["special_offers"] == []


def test_only_an_https_image_link_is_kept():
    rows = ap.parse_listings("standing desk", DAY, [
        item("B000000001", 1, image_url="https://m.media-amazon.com/images/I/61k.jpg"), item("B000000002", 2, image_url="javascript:alert(1)"),
        item("B000000003", 3, image_url="http://m.media-amazon.com/x.jpg"), item("B000000004", 4, image_url=None), item("B000000005", 5, image_url=7),
    ])
    assert [r["image_url"] for r in rows] == ["https://m.media-amazon.com/images/I/61k.jpg", None, None, None, None]


def _connector(monkeypatch, handler):
    monkeypatch.setattr(settings, "dataforseo_login", "login")
    monkeypatch.setattr(settings, "dataforseo_password", "secret")
    monkeypatch.setattr(settings, "amazon_poll_seconds", 12)  # two polling rounds
    real = httpx.AsyncClient
    monkeypatch.setattr(ap.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(ap.asyncio, "sleep", no_sleep)
    return ap.AmazonProductsConnector()


def test_searches_are_posted_polled_and_costed_and_one_failure_does_not_stop_the_rest(monkeypatch):
    polled = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/task_post"):
            import json

            posted = json.loads(request.content)
            assert all(t["location_code"] == 2840 and t["language_code"] == "en_US" for t in posted)
            return httpx.Response(200, json={"tasks": [
                {"id": "t-ok", "status_code": 20100, "cost": 0.003}, {"id": "t-bad", "status_code": 40501, "status_message": "Invalid field", "cost": 0},
                {"id": "t-slow", "status_code": 20100, "cost": 0.003}, {"id": "t-err", "status_code": 20100, "cost": 0.003}]})
        task_id = request.url.path.rsplit("/", 1)[-1]
        if task_id == "t-ok":
            polled["n"] += 1
            if polled["n"] == 1:  # queued the first time
                return httpx.Response(200, json={"tasks": [{"status_code": 40602, "status_message": "Task In Queue"}]})
            return httpx.Response(200, json={"tasks": [{"status_code": 20000, "result": [{"items": [item("B000000001", 1), item("B000000002", 2)]}]}]})
        if task_id == "t-err":
            return httpx.Response(200, json={"tasks": [{"status_code": 50000, "status_message": "Internal error"}]})
        return httpx.Response(200, json={"tasks": [{"status_code": 40601, "status_message": "Task Handed"}]})  # t-slow never finishes

    result = asyncio.run(_connector(monkeypatch, handler).fetch_for(["yoga mat", "bad phrase", "slow phrase", "err phrase"], DAY))
    assert [(r["phrase"], r["asin"]) for r in result.rows] == [("yoga mat", "B000000001"), ("yoga mat", "B000000002")]
    assert result.cost_usd == pytest.approx(0.009)  # what DataForSEO billed for the created tasks
    assert sorted(f.split(":")[0] for f in result.failed) == ["bad phrase", "err phrase", "slow phrase"]
    assert any("Invalid field" in f for f in result.failed) and any("still queued" in f for f in result.failed)


# --- the daily task ------------------------------------------------------------------------------------------------------------


class Stub:
    """Replaces the engine's database and quota calls and the connector, and remembers what the task asked."""

    def __init__(self, monkeypatch, phrases, last=None, switch=True, budget=True, rank=None, rank_switch=False, rank_budget=True):
        self.asked, self.reserved, self.inserted = [], [], []
        monkeypatch.setattr(settings, "amazon_snapshots_enabled", True)
        monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
        monkeypatch.setattr(settings, "dataforseo_login", "login")
        monkeypatch.setattr(settings, "dataforseo_password", "secret")
        monkeypatch.setattr(settings, "amazon_refresh_days", 6)
        monkeypatch.setattr(settings, "amazon_max_phrases_per_run", 60)
        outer = self

        async def seeds():
            return phrases

        async def dates(ps):
            return {p: d for p, d in (last or {}).items() if p in ps}

        async def on(name):
            assert name in ("amazon_snapshots", "rank_tracker_new_phrases")
            return switch if name == "amazon_snapshots" else rank_switch

        async def reserve(source, limit, period="month", cost=1):
            outer.reserved.append((source, cost))
            return budget if source == "dataforseo_amazon" else rank_budget

        async def ranked():
            return rank or []

        async def insert(rows):
            outer.inserted.extend(rows)
            return len(rows)

        class FakeConnector:
            async def fetch_for(self, due, today):
                outer.asked.append(list(due))
                return ap.AmazonResult(rows=[{"phrase": p, "asin": "B1"} for p in due], failed=[], cost_usd=0.003 * len(due))

        monkeypatch.setattr(tasks, "client_seed_keywords", seeds)
        monkeypatch.setattr(tasks, "amazon_snapshot_dates", dates)
        monkeypatch.setattr(tasks, "switch_is_on", on)
        monkeypatch.setattr(tasks, "try_reserve", reserve)
        monkeypatch.setattr(tasks, "insert_amazon_snapshots", insert)
        monkeypatch.setattr(tasks, "insert_amazon_sponsored", lambda rows: _zero())
        monkeypatch.setattr(tasks, "insert_amazon_related", lambda rows: _zero())
        monkeypatch.setattr(tasks, "rank_phrases", ranked)
        monkeypatch.setattr(ap, "AmazonProductsConnector", FakeConnector)


def test_the_task_takes_only_the_phrases_that_are_due(monkeypatch):
    today = date.today()
    stub = Stub(monkeypatch, ["new", "old", "fresh"], last={"old": today - timedelta(days=6), "fresh": today - timedelta(days=5)})
    out = asyncio.run(tasks._run_amazon_snapshots())
    assert stub.asked == [["new", "old"]]  # "fresh" was read 5 days ago, "old" 6
    assert out["due"] == 2 and out["inserted"] == 2 and out["cost_usd"] == pytest.approx(0.006)
    assert stub.reserved == [("dataforseo_amazon", 2)]  # the daily budget is claimed for what will be asked


def test_nothing_due_means_no_paid_call_and_a_run_is_capped(monkeypatch):
    today = date.today()
    stub = Stub(monkeypatch, ["a", "b"], last={"a": today, "b": today})
    assert asyncio.run(tasks._run_amazon_snapshots()) == {"phrases": 2, "due": 0} and stub.asked == [] and stub.reserved == []
    monkeypatch.setattr(settings, "amazon_max_phrases_per_run", 2)
    stub = Stub(monkeypatch, ["a", "b", "c", "d"])
    monkeypatch.setattr(settings, "amazon_max_phrases_per_run", 2)
    asyncio.run(tasks._run_amazon_snapshots())
    assert stub.asked == [["a", "b"]]  # the clients' own products come first, the rest wait for the next run


@pytest.mark.parametrize("what", ["env off", "no credentials", "admin switch off", "budget used up"])
def test_the_task_does_nothing_and_says_why_when_it_is_off_or_out_of_budget(monkeypatch, what):
    stub = Stub(monkeypatch, ["a"], switch=what != "admin switch off", budget=what != "budget used up")
    if what == "env off":
        monkeypatch.setattr(settings, "amazon_snapshots_enabled", False)
    if what == "no credentials":
        monkeypatch.setattr(settings, "dataforseo_login", "")
    out = asyncio.run(tasks._run_amazon_snapshots())
    assert out["skipped_disabled"] is True and stub.asked == [] and stub.inserted == []


def test_tracked_new_phrases_are_read_only_while_their_switch_is_on_with_their_own_refresh_and_budget(monkeypatch):
    today = date.today()
    off = Stub(monkeypatch, ["own"], rank=["new a", "new b"])
    asyncio.run(tasks._run_amazon_snapshots())
    assert off.asked == [["own"]]  # switch off: only the client's own phrase

    monkeypatch.setattr(settings, "amazon_rank_refresh_days", 1)  # daily
    on = Stub(monkeypatch, ["own"], last={"own": today - timedelta(days=2), "new a": today - timedelta(days=1), "own2": today},
              rank=["own", "new a", "new b"], rank_switch=True)
    out = asyncio.run(tasks._run_amazon_snapshots())
    assert on.asked == [["new a", "new b"]]  # "own" read 2 days ago (weekly), "new a" a day ago (daily: due), a phrase in both lists once
    assert out["rank_phrases_due"] == 2 and on.reserved == [("dataforseo_amazon_rank", 2)]

    spent = Stub(monkeypatch, ["own"], rank=["new a"], rank_switch=True, rank_budget=False)
    asyncio.run(tasks._run_amazon_snapshots())
    assert spent.asked == [["own"]]  # the rank tracker's own budget used up: the client phrases still run
