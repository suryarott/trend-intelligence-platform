"""The seasonal outlook: the history connector (batching, cost, a failed batch, the daily budget), saving only derived numbers, not paying
twice for a fresh read, the monthly job, the hook on a client's upload, and the schedule. The paid call is faked."""

import pytest
from celery.schedules import crontab

from app import keyword_cache as cache
from app import seasonal_outlook as outlook
import app.tasks  # noqa: F401 — registers the Celery tasks
from app.celery_app import celery_app
from app.config import settings
from app.connectors import dataforseo_history as hist
from app.jobs import seasonal_outlook_refresh as job
from app.search_history import month_number

NEWEST = month_number(2026, 8)  # an August: the next stretch is September to November


def months(base: float, peak: float, length: int = 56, newest: int = NEWEST) -> list[list[float]]:
    """Oldest first, like app/search_history.py::parse_items: `base` searches, `peak` every September to November."""
    return [[m, peak if m % 12 in (8, 9, 10) else base] for m in range(newest - length + 1, newest + 1)]


@pytest.fixture
async def cleanup(admin_conn):
    await admin_conn.execute("DELETE FROM job_runs WHERE job_name = 'seasonal_outlook_refresh'")  # nothing left by an earlier failed run may count here
    yield
    await admin_conn.execute("DELETE FROM job_runs WHERE job_name = 'seasonal_outlook_refresh'")
    await admin_conn.execute("DELETE FROM keyword_seasonal_outlook WHERE keyword LIKE 'zz %'")
    await admin_conn.execute("DELETE FROM keyword_search_volume WHERE keyword LIKE 'zz %'")


class FakeHistory:
    """Stands in for DataForSeoHistoryConnector: hands back the history it is given for the keywords asked for."""

    def __init__(self, histories, errors=(), cost=0.0126):
        self.histories, self.errors, self.cost_usd, self.asked = histories, list(errors), cost, []

    async def fetch(self, keywords):
        self.asked.append(list(keywords))
        return [{"keyword": k, "cpc": None, "competition": None, "months": self.histories.get(k, [])} for k in keywords], self.errors


def use(monkeypatch, fake):
    monkeypatch.setattr(outlook, "DataForSeoHistoryConnector", lambda: fake)
    return fake


async def volumes(admin_conn, **by_keyword):
    for keyword, volume in by_keyword.items():
        await admin_conn.execute("INSERT INTO keyword_search_volume (keyword, search_volume) VALUES ($1, $2)", keyword.replace("_", " "), volume)


async def row(admin_conn, keyword):
    return await admin_conn.fetchrow("SELECT * FROM keyword_seasonal_outlook WHERE keyword = $1", keyword)


# --- the connector --------------------------------------------------------------------------------------------------------------------


class FakeClient:
    posted: list = []
    plan: list = []

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json):
        FakeClient.posted.append(json[0]["keywords"])
        step = FakeClient.plan[len(FakeClient.posted) - 1]
        if isinstance(step, Exception):
            raise step
        asked = json[0]["keywords"]
        items = [{"keyword": k, "keyword_info": {"cpc": 0.5, "competition": 0.2, "monthly_searches": [{"year": 2026, "month": 8, "search_volume": 500}]}} for k in asked]
        status = step
        return type("R", (), {"json": lambda self: {"tasks": [{"status_code": status, "status_message": "x", "cost": 0.1 if status == 20000 else 0, "result": [{"items": items}]}]}})()


@pytest.fixture
def wire(monkeypatch):
    saved = []

    async def fake_archive(kind, source, body, **meta):
        saved.append((kind, source))

    reserved = []
    state = type("W", (), {"saved": saved, "reserved": reserved, "allow": 99})  # `allow`: how many batches the daily budget lets through

    async def fake_reserve(source, limit, period="month", cost=1):
        reserved.append((source, cost))
        return len(reserved) <= state.allow

    FakeClient.posted, FakeClient.plan = [], []
    monkeypatch.setattr(hist.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(hist, "archive", fake_archive)
    monkeypatch.setattr(hist, "try_reserve", fake_reserve)
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_login", "login")
    monkeypatch.setattr(settings, "dataforseo_password", "secret")
    return state


async def test_the_connector_asks_in_batches_of_700_archives_each_response_and_adds_up_the_real_cost(wire):
    FakeClient.plan = [20000, 20000, 20000]
    connector = hist.DataForSeoHistoryConnector()
    records, errors = await connector.fetch([f"zz k{i}" for i in range(1401)])
    assert [len(p) for p in FakeClient.posted] == [700, 700, 1] and errors == []
    assert len(records) == 1401 and records[0]["months"] and connector.cost_usd == pytest.approx(0.3)
    assert wire.saved == [("api", "dataforseo_historical_search_volume")] * 3  # the raw response is kept, same path as the backfill
    assert wire.reserved == [("dataforseo_history", 700), ("dataforseo_history", 700), ("dataforseo_history", 1)]


async def test_a_failed_batch_is_reported_and_the_others_still_run(wire):
    FakeClient.plan = [20000, 40501, RuntimeError("timed out"), 20000]
    connector = hist.DataForSeoHistoryConnector()
    records, errors = await connector.fetch([f"zz k{i}" for i in range(2800)])
    assert len(FakeClient.posted) == 4 and len(records) == 1400 and len(errors) == 2
    assert "40501" in errors[0] and "timed out" in errors[1]
    assert connector.cost_usd == pytest.approx(0.2)  # only the answers that came back are counted


async def test_the_daily_budget_stops_further_batches_without_spending(wire):
    wire.allow = 1
    FakeClient.plan = [20000, 20000, 20000]
    connector = hist.DataForSeoHistoryConnector()
    records, errors = await connector.fetch([f"zz k{i}" for i in range(2100)])
    assert len(FakeClient.posted) == 1 and len(records) == 700 and len(errors) == 1 and "budget" in errors[0]  # it stops, not keeps asking


def test_the_connector_refuses_to_start_when_switched_off_or_without_a_login(monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", False)
    with pytest.raises(RuntimeError, match="disabled"):
        hist.DataForSeoHistoryConnector()
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_login", "")
    with pytest.raises(RuntimeError, match="login"):
        hist.DataForSeoHistoryConnector()


# --- reading and saving ---------------------------------------------------------------------------------------------------------------


async def test_a_keyword_is_read_and_only_the_derived_numbers_are_saved(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_sandals=9000)
    fake = use(monkeypatch, FakeHistory({"zz sandals": months(100, 400)}))
    out = await outlook.refresh_outlook_for(["ZZ  Sandals"])
    assert fake.asked == [["zz sandals"]] and (out["computed"], out["signals"], out["cost_usd"]) == (1, {"ramp": 1}, 0.0126)
    r = await row(admin_conn, "zz sandals")
    assert (r["signal"], str(r["as_of"]), r["searches_3m"], float(r["last_year_pct"]), float(r["two_years_ago_pct"]), r["months_of_history"]) == ("ramp", "2026-08-01", 100, 300.0, 300.0, 56)
    assert str(r["last_year_pct"]) == "300.0"  # a clean decimal, not the float's 299.99999999999994
    assert {c for c in r.keys()} == {"id", "keyword", "signal", "as_of", "searches_3m", "last_year_pct", "two_years_ago_pct", "months_of_history", "note", "computed_at"}  # no series


async def test_keywords_too_small_for_a_read_are_not_looked_up_and_a_keyword_with_nothing_from_google_is_recorded(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_big=5000, zz_tiny=99, zz_empty=800, zz_edge=100)
    fake = use(monkeypatch, FakeHistory({"zz big": months(100, 400)}))  # nothing for "zz empty"
    out = await outlook.refresh_outlook_for(["zz big", "zz tiny", "zz empty", "zz unknown", "zz edge"])
    assert fake.asked == [["zz big", "zz edge", "zz empty"]] and out["skipped_small"] == 2  # 100 searches is enough; 99 and a keyword not in the cache are not
    empty = await row(admin_conn, "zz empty")
    assert (empty["signal"], empty["note"]) == ("insufficient", "no figures from Google")  # recorded, so it is not paid for again each time
    assert await row(admin_conn, "zz tiny") is None


async def test_a_fresh_read_is_not_paid_for_again_unless_forced_or_old(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_sandals=9000)
    fake = use(monkeypatch, FakeHistory({"zz sandals": months(100, 400)}))
    await outlook.refresh_outlook_for(["zz sandals"])
    again = await outlook.refresh_outlook_for(["zz sandals"])
    assert again["already_fresh"] == 1 and again["computed"] == 0 and len(fake.asked) == 1
    await outlook.refresh_outlook_for(["zz sandals"], force=True)
    assert len(fake.asked) == 2
    await admin_conn.execute("UPDATE keyword_seasonal_outlook SET computed_at = now() - interval '26 days' WHERE keyword = 'zz sandals'")
    await outlook.refresh_outlook_for(["zz sandals"])
    assert len(fake.asked) == 3  # older than 25 days: a new month of history is probably there
    assert await admin_conn.fetchval("SELECT computed_at > now() - interval '1 minute' FROM keyword_seasonal_outlook WHERE keyword = 'zz sandals'")  # and the read is dated again


async def test_a_keyword_that_stopped_reporting_is_not_read_as_current(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_current=5000, zz_stale=5000)
    use(monkeypatch, FakeHistory({"zz current": months(100, 400), "zz stale": months(100, 400, newest=NEWEST - 3)}))
    await outlook.refresh_outlook_for(["zz current", "zz stale"])
    assert (await row(admin_conn, "zz current"))["signal"] == "ramp"
    stale = await row(admin_conn, "zz stale")
    assert stale["signal"] == "insufficient" and "recent" in stale["note"]  # judged against the newest month in the batch


async def test_a_second_read_replaces_the_first_and_errors_and_cost_come_back(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_sandals=9000)
    use(monkeypatch, FakeHistory({"zz sandals": months(100, 400)}))
    await outlook.refresh_outlook_for(["zz sandals"])
    use(monkeypatch, FakeHistory({"zz sandals": months(500, 500)}, errors=["one batch failed"], cost=0.02))
    out = await outlook.refresh_outlook_for(["zz sandals"], force=True)
    assert out["errors"] == ["one batch failed"] and out["cost_usd"] == 0.02
    assert (await row(admin_conn, "zz sandals"))["signal"] == "none"
    assert await admin_conn.fetchval("SELECT count(*) FROM keyword_seasonal_outlook WHERE keyword = 'zz sandals'") == 1


async def test_with_dataforseo_switched_off_it_says_so_and_saves_nothing(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_sandals=9000)
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", False)
    out = await outlook.refresh_outlook_for(["zz sandals"])
    assert out["computed"] == 0 and "disabled" in out["errors"][0] and await row(admin_conn, "zz sandals") is None


# --- the monthly job, the upload hook and the schedule -------------------------------------------------------------------------------


async def test_the_monthly_job_rereads_every_tracked_keyword_with_enough_searches(admin_conn, monkeypatch, cleanup):
    await volumes(admin_conn, zz_a=900, zz_b=700, zz_small=20)
    fresh = use(monkeypatch, FakeHistory({"zz a": months(100, 400), "zz b": months(100, 100)}))
    await outlook.refresh_outlook_for(["zz a"])  # an earlier read this month, for example from a client's upload
    fresh.asked.clear()
    out = await job.run_seasonal_outlook_refresh()
    assert {"zz a", "zz b"} <= set(fresh.asked[0]) and "zz small" not in fresh.asked[0]  # forced: the earlier read is redone
    assert out["computed"] >= 2 and out["signals"].get("ramp", 0) >= 1
    assert await admin_conn.fetch("SELECT status FROM job_runs WHERE job_name = 'seasonal_outlook_refresh'") != []  # recorded for Admin Monitoring under this name
    assert [r["status"] for r in await admin_conn.fetch("SELECT status FROM job_runs WHERE job_name = 'seasonal_outlook_refresh'")] == ["ok"]


async def test_an_upload_gets_its_outlook_in_the_same_call_and_a_failure_there_never_breaks_the_volumes(admin_conn, monkeypatch, cleanup):
    async def volumes_only(keywords):
        return {"keywords": len(keywords), "fetched": len(keywords), "already_fresh": 0, "errors": [], "cost_usd": 0.01}

    monkeypatch.setattr(cache, "_refresh_search_volume_for", volumes_only)
    await volumes(admin_conn, zz_sandals=9000)
    use(monkeypatch, FakeHistory({"zz sandals": months(100, 400)}, cost=0.0126))
    out = await cache.refresh_search_volume_for(["zz sandals"])
    assert out["fetched"] == 1 and out["outlook"]["computed"] == 1 and out["cost_usd"] == pytest.approx(0.0226)  # both prices counted
    assert (await row(admin_conn, "zz sandals"))["signal"] == "ramp"

    async def boom(keywords, force=False):
        raise ValueError("history is down")

    monkeypatch.setattr(outlook, "refresh_outlook_for", boom)
    out = await cache.refresh_search_volume_for(["zz sandals"])
    assert out["fetched"] == 1 and out["errors"] == [] and out["outlook"]["errors"] == ["history is down"] and out["cost_usd"] == 0.01


async def test_the_outlook_is_asked_for_the_phrase_and_its_broader_phrases_like_the_volumes_are(monkeypatch):
    asked = []

    async def capture(keywords, force=False):
        asked.append(sorted(keywords))
        return {"errors": [], "cost_usd": 0.0}

    async def volumes_only(keywords):
        return {"keywords": len(keywords), "errors": [], "cost_usd": 0.0}

    monkeypatch.setattr(cache, "_refresh_search_volume_for", volumes_only)
    monkeypatch.setattr(outlook, "refresh_outlook_for", capture)
    await cache.refresh_search_volume_for(["ZZ Foldable Aluminum Laptop Stand"])
    # the broader phrases drop LEADING words, so the "zz" marker goes first too
    assert asked == [["aluminum laptop stand", "foldable aluminum laptop stand", "laptop stand", "zz foldable aluminum laptop stand"]]


def test_the_job_runs_on_the_16th_at_half_past_three_and_is_a_registered_task():
    entry = celery_app.conf.beat_schedule["run-seasonal-outlook-refresh"]
    assert entry["task"] == "app.tasks.run_seasonal_outlook_refresh" and entry["task"] in celery_app.tasks
    assert entry["schedule"] == crontab(minute=30, hour=3, day_of_month=16)
