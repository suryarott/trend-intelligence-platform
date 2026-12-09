"""Google rank tracker collector (app/connectors/google_serp.py and the daily task): Google's organic results are kept in order with their
domain, other page blocks are listed, searches go to the standard queue in the market's country and are polled with their real cost, and
the task reads only due phrases, only while its paid switch is on, and stops at its budget."""

import asyncio
import json
from datetime import date, timedelta

import httpx

from app import tasks
from app.config import MARKET, settings
from app.connectors import google_serp as gs

DAY = date(2026, 12, 9)


def organic(rank, domain, position=None, **over):
    return {"type": "organic", "rank_group": rank, "rank_absolute": position or rank, "domain": domain, "url": f"https://{domain}/p",
            "title": f"Result {rank}", **over}


def test_organic_results_are_kept_in_order_and_other_blocks_are_listed_once():
    row = gs.parse_serp("cork yoga mat", DAY, 30, [
        {"type": "ai_overview"}, organic(2, "WWW.Example.com", 4), organic(1, "rival.com", 3), {"type": "people_also_ask"},
        {"type": "ai_overview"}, organic(3, "bad domain!"), organic(4, "evil.com", url="javascript:alert(1)"), organic(None, "x.com"),
    ])
    assert [(r["rank"], r["position"], r["domain"]) for r in row["results"]] == [(1, 3, "rival.com"), (2, 4, "www.example.com"), (4, 4, "evil.com")]
    assert row["results"][2]["url"] is None  # only http(s) links are kept: the page shows them as links
    assert row["features"] == ["ai_overview", "people_also_ask"]
    assert (row["phrase"], row["captured_on"], row["depth"]) == ("cork yoga mat", DAY, 30)


def _connector(monkeypatch, handler):
    monkeypatch.setattr(settings, "dataforseo_login", "login")
    monkeypatch.setattr(settings, "dataforseo_password", "secret")
    monkeypatch.setattr(settings, "google_rank_poll_seconds", 30)  # two polling rounds
    real = httpx.AsyncClient
    monkeypatch.setattr(gs.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(gs.asyncio, "sleep", no_sleep)
    return gs.GoogleSerpConnector()


def test_searches_go_to_the_standard_queue_in_the_markets_country_and_failures_do_not_stop_the_rest(monkeypatch):
    posted = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/task_post"):
            body = json.loads(request.content)
            posted.extend(body)
            return httpx.Response(200, json={"tasks": [
                {"id": "t1", "status_code": 20100, "cost": 0.0018}, {"status_code": 40501, "status_message": "Invalid Field", "cost": 0},
                {"id": "t3", "status_code": 20100, "cost": 0.0018},
            ]})
        if request.url.path.endswith("/task_get/advanced/t1"):
            return httpx.Response(200, json={"tasks": [{"status_code": 20000, "result": [{"items": [organic(1, "example.com")]}]}]})
        return httpx.Response(200, json={"tasks": [{"status_code": 40602, "status_message": "In queue"}]})

    result = asyncio.run(_connector(monkeypatch, handler).fetch_for(["cork mat", "bad", "slow"], DAY))
    assert {(p["priority"], p["location_code"], p["language_code"], p["device"], p["depth"]) for p in posted} == {
        (1, MARKET.location_code, MARKET.google_language, "desktop", settings.google_rank_depth)}
    assert [r["phrase"] for r in result.rows] == ["cork mat"] and result.rows[0]["results"][0]["domain"] == "example.com"
    assert [f.split(":")[0] for f in result.failed] == ["bad", "slow"]
    assert round(result.cost_usd, 4) == 0.0036


class _Stub:
    def __init__(self, monkeypatch, phrases, last=None, switch=True, budget=True):
        monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
        monkeypatch.setattr(settings, "dataforseo_login", "login")
        monkeypatch.setattr(settings, "dataforseo_password", "secret")
        monkeypatch.setattr(settings, "google_rank_refresh_days", 7)
        monkeypatch.setattr(settings, "google_rank_max_phrases_per_run", 2)
        self.asked, self.reserved, self.switches = [], [], []
        stub = self

        async def listed():
            return phrases

        async def dates(ps):
            return {p: d for p, d in (last or {}).items() if p in ps}

        async def on(name):
            stub.switches.append(name)
            return switch

        async def reserve(key, limit, period, cost):
            stub.reserved.append((key, limit, cost))
            return budget

        async def insert(rows):
            return len(rows)

        class FakeConnector:
            async def fetch_for(self, due, today):
                stub.asked = due
                return gs.GoogleResult(rows=[{"phrase": p} for p in due], cost_usd=0.0018 * len(due))

        monkeypatch.setattr(tasks, "google_phrases", listed)
        monkeypatch.setattr(tasks, "google_serp_dates", dates)
        monkeypatch.setattr(tasks, "switch_is_on", on)
        monkeypatch.setattr(tasks, "try_reserve", reserve)
        monkeypatch.setattr(tasks, "insert_google_serps", insert)
        monkeypatch.setattr(gs, "GoogleSerpConnector", FakeConnector)


def test_only_due_phrases_are_read_capped_per_run_and_counted_against_the_budget(monkeypatch):
    today = date.today()
    stub = _Stub(monkeypatch, ["fresh", "old", "new a", "new b"], last={"fresh": today - timedelta(days=2), "old": today - timedelta(days=8)})
    out = asyncio.run(tasks._run_google_ranks())
    assert stub.asked == ["old", "new a"]  # fresh is not due; the run takes at most 2
    assert stub.reserved == [("dataforseo_google_rank", settings.google_rank_daily_budget, 2)]
    assert (out["due"], out["inserted"], out["cost_usd"]) == (2, 2, 0.0036)
    assert stub.switches == ["google_rank_tracker"]


def test_nothing_is_bought_while_switched_off_or_over_budget(monkeypatch):
    stub = _Stub(monkeypatch, ["a"], switch=False)
    assert asyncio.run(tasks._run_google_ranks())["skipped_disabled"] and stub.asked == [] and stub.reserved == []
    stub = _Stub(monkeypatch, ["a"], budget=False)
    out = asyncio.run(tasks._run_google_ranks())
    assert out["reason"] == "the daily Google search budget is used up" and stub.asked == []


def test_the_google_read_is_scheduled_daily_after_the_amazon_read():
    from app.celery_app import celery_app

    s = celery_app.conf.beat_schedule["run-google-ranks"]
    assert (s["task"], sorted(s["schedule"].hour), sorted(s["schedule"].minute)) == ("app.tasks.run_google_ranks", [6], [0])
