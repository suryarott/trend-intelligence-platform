"""Keyword dynamics (app/keyword_dynamics.py, app/jobs/keyword_dynamics_refresh.py): the real responses of the 2026-10-16 probe are read into
clean keyword lists (close variants and off-topic keywords dropped), Bing's clicks are summed per keyword, and the weekly job saves both
marketplaces with clicks, never pays twice in a week, keeps going when one call fails, and is off unless switched on. The paid calls are faked."""

import json
from datetime import date
from pathlib import Path

import pytest
from celery.schedules import crontab

import app.tasks  # noqa: F401 — registers the Celery tasks
from app import keyword_dynamics as kd
from app.celery_app import celery_app
from app.config import settings
from app.jobs import keyword_dynamics_refresh as job

FIXTURES = Path(__file__).parent / "fixtures" / "keyword_dynamics"
GOOGLE = json.loads((FIXTURES / "google.json").read_text(encoding="utf-8"))
AMAZON = json.loads((FIXTURES / "amazon.json").read_text(encoding="utf-8"))
BING = json.loads((FIXTURES / "bing.json").read_text(encoding="utf-8"))
DAY = date(2026, 10, 19)


# --- reading the responses ---------------------------------------------------------------------------------------------------------


def test_words_match_singular_and_plural_spelling_and_ending_and_ignore_filler():
    assert kd.contains_phrase("dog beds for large dogs", "dog bed")
    assert kd.contains_phrase("orthopaedic dog bed", "orthopedic dog bed")
    assert kd.contains_phrase("elevated bed for dog", "elevate dog bed")
    assert kd.contains_phrase("puppies bed", "puppy bed")
    assert not kd.contains_phrase("dog toys", "dog bed")
    assert kd.stems("dog bed for human") == kd.stems("dog human bed")


def test_google_suggestions_become_a_clean_list_biggest_first():
    rows = kd.google_keywords(GOOGLE["tasks"][0]["result"][0]["items"], "dog bed")
    words = [r["keyword"] for r in rows]
    assert words[:4] == ["dog bed", "dog bed orthopaedic", "dog bed human", "dog bed stair"]
    assert len(rows) <= kd.KEEP and len({kd.stems(w) for w in words}) == len(words)  # no two with the same words
    assert not any(len(set(w.split())) < len(w.split()) for w in words)  # "dog bed dog" and the like are gone
    assert "bed dog" not in words and "dog bed for human" not in words  # word order and filler variants count once
    top = rows[0]
    assert (top["search_volume"], top["change_3m_pct"], top["intent"], top["difficulty"], top["cpc"]) == (110000, 22, "transactional", 17, 2.04)
    assert len(top["monthly"]) == 12 and top["monthly"][-1] == 110000  # oldest first: the newest month last
    assert [r["search_volume"] for r in rows] == sorted((r["search_volume"] for r in rows), reverse=True)


def test_a_tie_keeps_the_phrase_in_its_own_word_order():
    item = lambda k: {"keyword": k, "keyword_info": {"search_volume": 500, "monthly_searches": [{"year": 2026, "month": 9, "search_volume": 500}]}}  # noqa: E731
    assert [r["keyword"] for r in kd.google_keywords([item("bed dog"), item("dog bed")], "dog bed")] == ["dog bed"]


def item(keyword, volume, months=None):
    return {"keyword": keyword, "keyword_info": {"search_volume": volume, "monthly_searches": months or [{"year": 2026, "month": 9, "search_volume": volume}]}}


def test_a_repeated_word_row_never_wins_even_with_more_searches():
    rows = kd.google_keywords([item("dog bed dog", 900), item("dog bed", 500, [{"year": 2026, "month": 8, "search_volume": 400}])], "dog bed")
    assert [r["keyword"] for r in rows] == ["dog bed"]


def test_months_are_put_oldest_first_whatever_order_they_come_in():
    months = [{"year": 2026, "month": 9, "search_volume": 300}, {"year": 2025, "month": 10, "search_volume": 100}, {"year": 2026, "month": 1, "search_volume": 200}]
    assert kd.google_keywords([item("dog bed", 300, months)], "dog bed")[0]["monthly"] == [100, 200, 300]


def test_at_most_keep_keywords_per_marketplace():
    rows = [item(f"dog bed {w}", 1000 - i, [{"year": 2026, "month": 9, "search_volume": 1000 - i}]) for i, w in enumerate("abcdefghijklmnopqrst")]
    assert len(kd.google_keywords(rows, "dog bed")) == kd.KEEP
    amazon = {"items": [{"keyword_data": {"keyword": f"dog bed {w}", "keyword_info": {"search_volume": 100 + i}}} for i, w in enumerate("abcdefghijklmnopqrst")]}
    assert len(kd.amazon_keywords(amazon, "dog bed")) == kd.KEEP


def test_the_amazon_seed_counts_even_when_it_is_not_among_the_items():
    result = {"seed_keyword_data": {"keyword": "dog bed", "keyword_info": {"search_volume": 53556}}, "items": []}
    assert [(r["keyword"], r["search_volume"]) for r in kd.amazon_keywords(result, "dog bed")] == [("dog bed", 53556)]


def test_amazon_related_keywords_keep_only_those_with_every_word_of_the_phrase():
    rows = kd.amazon_keywords(AMAZON["tasks"][0]["result"][0], "dog bed")
    assert [(r["keyword"], r["search_volume"]) for r in rows] == [("dog bed", 53556), ("dog beds for large dogs", 7180), ("dog beds for medium dogs", 2730)]
    assert all(r["monthly"] is None and r["change_3m_pct"] is None for r in rows)  # Amazon gives the volume only


def test_bing_clicks_and_impressions_are_summed_over_devices_and_positions():
    clicks = kd.bing_clicks(BING["tasks"][0]["result"])
    assert clicks["dog bed"] == (86, 2990) and clicks["dog bed for small dogs"] == (0, 4) and len(clicks) == 8
    assert kd.bing_clicks([{"keyword": "x", "keyword_kpi": {"desktop": [{"clicks": 2, "impressions": 9}], "mobile": [{"clicks": 1}], "tablet": None}}]) == {"x": (3, 9)}


# --- the weekly job ----------------------------------------------------------------------------------------------------------------


class FakeClient:
    """Stands in for httpx.AsyncClient: answers each endpoint with the probe's response for the phrase asked (or an error)."""

    calls: list = []
    fail: set = set()

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json):
        body = json[0]
        FakeClient.calls.append((url.rsplit("/v3/", 1)[1], body.get("keyword") or len(body.get("keywords", []))))
        if body.get("keyword") in FakeClient.fail or ("bing" in url and "bing" in FakeClient.fail):
            raise RuntimeError("network down")

        class Response:
            def __init__(self, data):
                self._data = data

            def json(self):
                return self._data

        if "keyword_suggestions" in url:
            return Response(GOOGLE)
        if "related_keywords" in url:
            return Response(AMAZON)
        return Response(BING)


@pytest.fixture
async def seeds(admin_conn, monkeypatch):
    monkeypatch.setattr(job.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(settings, "keyword_dynamics_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_login", "login")
    monkeypatch.setattr(settings, "dataforseo_password", "secret")
    FakeClient.calls, FakeClient.fail = [], set()
    saved = await admin_conn.fetch("SELECT keyword, rank FROM collector_seed_keywords")
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ('dog bed', 1), ('zz other phrase', 2)")
    await admin_conn.execute("DELETE FROM keyword_dynamics")
    await admin_conn.execute("DELETE FROM job_runs WHERE job_name = 'keyword_dynamics_refresh'")
    yield
    await admin_conn.execute("DELETE FROM keyword_dynamics")
    await admin_conn.execute("DELETE FROM job_runs WHERE job_name = 'keyword_dynamics_refresh'")
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    for r in saved:
        await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ($1, $2)", r["keyword"], r["rank"])


async def test_the_job_saves_both_marketplaces_with_clicks_and_the_real_cost(seeds, admin_conn):
    out = await job.run_keyword_dynamics_refresh(DAY)
    assert out["phrases"] == 2 and out["errors"] == []
    assert out["cost_usd"] == round(2 * (0.024 + 0.01284) + 0.09, 4)  # what each fake response says it cost
    rows = await admin_conn.fetch("SELECT * FROM keyword_dynamics WHERE phrase = 'dog bed' ORDER BY marketplace, search_volume DESC")
    by = {(r["marketplace"], r["keyword"]): r for r in rows}
    assert by[("google", "dog bed")]["search_volume"] == 110000 and by[("google", "dog bed")]["clicks"] == 86
    assert by[("google", "dog bed")]["impressions"] == 2990 and by[("google", "dog bed")]["captured_on"] == DAY
    assert by[("amazon", "dog beds for large dogs")]["clicks"] == 69  # Bing's clicks are per keyword, whichever marketplace found it
    assert by[("amazon", "dog bed")]["search_volume"] == 53556
    assert by[("google", "dog bed orthopaedic")]["clicks"] is None  # Bing was not asked about it in the probe: no clicks, not zero
    assert await admin_conn.fetchval("SELECT count(*) FROM keyword_dynamics WHERE phrase = 'zz other phrase'") == 0  # its words are in no keyword
    bing_calls = [c for c in FakeClient.calls if "bing" in c[0]]
    assert len(bing_calls) == 1 and bing_calls[0][1] == len({r["keyword"] for r in rows})  # one Bing call for every kept keyword


async def test_a_phrase_read_this_week_is_not_paid_for_again(seeds):
    await job.run_keyword_dynamics_refresh(DAY)
    FakeClient.calls = []
    out = await job.run_keyword_dynamics_refresh(date(2026, 10, 24))  # five days later
    assert out["phrases"] == 1 and all(c[1] != "dog bed" for c in FakeClient.calls)  # only the phrase that saved nothing is asked again


async def test_one_failed_phrase_or_a_failed_bing_call_does_not_lose_the_rest(seeds, admin_conn):
    FakeClient.fail = {"zz other phrase", "bing"}
    out = await job.run_keyword_dynamics_refresh(DAY)
    assert out["phrases"] == 1 and len(out["errors"]) == 2
    assert await admin_conn.fetchval("SELECT count(*) FROM keyword_dynamics WHERE phrase = 'dog bed' AND clicks IS NULL") > 0


async def test_a_refused_call_is_reported_and_its_answer_ignored(seeds, monkeypatch, admin_conn):
    refused = {"tasks": [{"status_code": 40200, "status_message": "Payment Required.", "cost": 0, "result": GOOGLE["tasks"][0]["result"]}]}
    real_post = FakeClient.post

    async def post(self, url, json):
        response = await real_post(self, url, json)
        if "keyword_suggestions" in url:
            response._data = refused
        return response

    monkeypatch.setattr(FakeClient, "post", post)
    out = await job.run_keyword_dynamics_refresh(DAY)
    assert any("40200" in e for e in out["errors"])
    assert await admin_conn.fetchval("SELECT count(*) FROM keyword_dynamics WHERE marketplace = 'google'") == 0  # a refused call's rows are not used


async def test_off_unless_switched_on_and_capped(seeds, monkeypatch):
    monkeypatch.setattr(settings, "keyword_dynamics_enabled", False)
    assert "skipped" in await job.run_keyword_dynamics_refresh(DAY) and FakeClient.calls == []
    monkeypatch.setattr(settings, "keyword_dynamics_enabled", True)
    monkeypatch.setattr(settings, "keyword_dynamics_max_phrases", 1)
    assert (await job.run_keyword_dynamics_refresh(DAY))["phrases"] == 1  # rank order: only the first phrase


def test_it_runs_weekly_on_monday():
    entry = celery_app.conf.beat_schedule["run-keyword-dynamics-refresh"]
    assert entry["task"] == "app.tasks.run_keyword_dynamics_refresh" and entry["schedule"] == crontab(minute=0, hour=4, day_of_week=1)


async def test_in_india_bing_is_not_asked_and_the_keywords_have_no_clicks(seeds, monkeypatch, admin_conn):
    from app.config import MARKETS

    monkeypatch.setattr(job, "MARKET", MARKETS["IN"])
    monkeypatch.setattr(job, "LOCATION_CODE", MARKETS["IN"].location_code)
    out = await job.run_keyword_dynamics_refresh(DAY)
    assert out["errors"] == [] and FakeClient.calls and not any("bing" in c[0] for c in FakeClient.calls)  # DataForSEO's Bing data has no India
    assert await admin_conn.fetchval("SELECT count(*) FROM keyword_dynamics WHERE clicks IS NOT NULL") == 0
