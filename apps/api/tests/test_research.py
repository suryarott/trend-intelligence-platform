"""Market Research: parsing a DataForSEO Google Trends result, and the
endpoint's cache + daily cap (the paid call is faked)."""

import json
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.auth.dependencies import CurrentUser
from app.config import settings
from app.connectors import dataforseo_trends as trends
from app.connectors.dataforseo_trends import TrendsAPIError, parse_report
from app.db import fresh_worker_session, set_tenant
from app.routers import research


def _graph(keywords, rows, start=date(2025, 10, 5)):
    """rows: one list of values per point; the last point is the partial week."""
    data = [
        {"date_from": (start + timedelta(days=7 * i)).isoformat(), "missing_data": i == len(rows) - 1, "values": v}
        for i, v in enumerate(rows)
    ]
    return {"type": "google_trends_graph", "keywords": keywords, "data": data}


def _result(keywords, rows, **extra):
    return {"items": [_graph(keywords, rows)] + extra.get("items", []), "check_url": "https://trends.google.com/x"}


def test_single_keyword_report_summarises_regions_and_related():
    values = [[10]] * 8 + [[20]] * 4 + [[40]] * 4 + [[999]]  # last = partial week, must be ignored
    result = _result(["dog bed"], values, items=[
        {"type": "google_trends_map", "keywords": ["dog bed"], "data": [
            {"geo_name": "Ohio", "values": [40]}, {"geo_name": "Texas", "values": [100]}, {"geo_name": "Maine", "values": [0]}]},
        {"type": "google_trends_queries_list", "keywords": ["dog bed"], "data": {
            "top": [{"query": "large dog bed", "value": 100}], "rising": [{"query": "dog sofa bed", "value": 650}]}},
        {"type": "google_trends_topics_list", "keywords": ["dog bed"], "data": {
            "top": [{"topic_title": "Dog", "topic_type": "Animal", "value": 98}], "rising": []}},
    ])
    report = parse_report(result, ["dog bed"])
    assert len(report["series"]) == 16 and report["series"][-1]["values"] == {"dog bed": 40}
    s = report["summary"][0]
    assert (s["latest"], s["change_pct"], s["direction"], s["peak_value"]) == (40, 100.0, "rising", 40)
    assert s["headline"].startswith("Search interest in “dog bed” is rising (+100%")
    assert [r["region"] for r in report["regions"]] == ["Texas", "Ohio"]  # zero-interest Maine dropped, strongest first
    assert report["related_queries"]["rising"] == [{"name": "dog sofa bed", "value": 650}]
    assert report["related_topics"]["top"][0] == {"name": "Dog", "kind": "Animal", "value": 98}


def test_comparison_uses_the_combined_map_and_has_no_related_lists():
    rows = [[12, 2]] * 20 + [[0, 0]]
    result = _result(["dog bed", "cat toys"], rows, items=[
        {"type": "google_trends_map", "keywords": ["dog bed", "cat toys"], "data": [{"geo_name": "Ohio", "values": [93, 7]}]},
        {"type": "google_trends_map", "keywords": ["dog bed"], "data": [{"geo_name": "Ohio", "values": [100]}]},
    ])
    report = parse_report(result, ["dog bed", "cat toys"])
    assert report["regions"] == [{"region": "Ohio", "values": {"dog bed": 93, "cat toys": 7}}]
    assert [s["keyword"] for s in report["summary"]] == ["dog bed", "cat toys"]
    assert report["related_queries"] is None and report["related_topics"] is None
    # a keyword called "date" cannot clobber the point's date
    assert parse_report(_result(["date"], [[5]] * 6), ["date"])["series"][0]["date"] == "2025-10-05"


def test_five_year_series_reports_the_peak_month_only_when_clearly_seasonal():
    start = date(2021, 10, 3)
    pts = [start + timedelta(days=7 * i) for i in range(261)]
    seasonal = [[100 if d.month == 12 else 10] for d in pts] + [[0]]
    flat = [[50]] * 261 + [[0]]
    assert parse_report({"items": [_graph(["x"], seasonal, start)]}, ["x"])["summary"][0]["peak_month"] == "December"
    assert parse_report({"items": [_graph(["x"], flat, start)]}, ["x"])["summary"][0]["peak_month"] is None


def test_no_data_is_an_error_not_an_empty_chart():
    with pytest.raises(TrendsAPIError):
        parse_report(_result(["zzzz"], [[0]]), ["zzzz"])


def test_request_cleans_keywords():
    req = research.ReportRequest(keywords=["  Dog   Bed ", "dog bed", "", "Cat toys"])
    assert req.keywords == ["Dog Bed", "Cat toys"]
    for bad in ([], [" "], ["x" * 101], ["a", "b", "c", "d", "e", "f"]):
        with pytest.raises(ValueError):
            research.ReportRequest(keywords=bad)


async def test_same_search_is_read_back_free_and_the_daily_cap_holds(make_org, admin_conn, monkeypatch):
    calls = []

    async def fake_explore(self, keywords, location_code, time_range):
        calls.append((keywords, location_code, time_range))
        return _result(keywords, [[10]] * 6), 0.011

    monkeypatch.setattr(trends.TrendsAPI, "__init__", lambda self, client=None: None)
    monkeypatch.setattr(trends.TrendsAPI, "explore", fake_explore)
    monkeypatch.setattr(settings, "research_reports_per_org_per_day", 2)
    org_id = await make_org()
    user_id = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles LIMIT 1), $2) RETURNING id",
        org_id, f"{uuid.uuid4().hex[:8]}@test.invalid",
    )
    user = CurrentUser(user_id=user_id, organization_id=org_id, role="client_admin")

    async def run(*keywords, location="US"):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await research.create_report(research.ReportRequest(keywords=list(keywords), location=location), user, db)

    try:
        first = await run("dog bed")
        again = await run("Dog Bed")  # case-insensitive: same search
        assert (first.cached, again.cached, again.id, len(calls)) == (False, True, first.id, 1)
        assert calls[0] == (["dog bed"], 2840, "past_12_months")
        assert float(await admin_conn.fetchval("SELECT cost_usd FROM research_reports WHERE id = $1", first.id)) == 0.011

        await run("dog bed", location="worldwide")  # different search: second paid call, no location code
        assert calls[1][1] is None
        with pytest.raises(HTTPException) as err:
            await run("cat toys")
        assert err.value.status_code == 429 and len(calls) == 2
        await run("dog bed")  # a repeat is still free once the cap is hit

        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            assert len(await research.list_reports(user, db)) == 2
            assert (await research.get_report(first.id, user, db)).report["keywords"] == ["dog bed"]
    finally:
        await admin_conn.execute("DELETE FROM research_reports WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM users WHERE organization_id = $1", org_id)


def test_a_keyword_with_no_reading_in_some_weeks_still_gives_a_report():
    """Reproduces the 2026-10-05 bug: five keywords, and Google leaves a blank (null) for the weeks a
    keyword has too little search volume. That crashed the report ("int + None") and the screen showed a
    generic error. A blank means no measurable interest, so it counts as 0."""
    keywords = ["loafers", "sneakers", "slipon sneakers", "flipflops", "business formal shoes"]
    rows = [[40, 30, None, 12, None]] * 10 + [[48, 35, 4, None, 2]] * 6 + [[0, 0, 0, 0, 0]]  # last = partial week
    result = _result(keywords, rows, items=[
        {"type": "google_trends_map", "keywords": keywords, "data": [
            {"geo_name": "Ohio", "values": [40, None, 5, None, 1]}, {"geo_name": "Texas", "values": [None, None, None, None, None]},
            {"geo_name": "Maine", "values": [None, 12, None, 3, None]}]},
    ])
    report = parse_report(result, keywords)
    by_keyword = {s["keyword"]: s for s in report["summary"]}
    assert set(by_keyword) == set(keywords)
    assert by_keyword["slipon sneakers"]["latest"] == 4 and by_keyword["slipon sneakers"]["peak_value"] == 4  # blanks count as 0
    assert report["series"][0]["values"] == {"loafers": 40, "sneakers": 30, "slipon sneakers": 0, "flipflops": 12, "business formal shoes": 0}
    assert [r["region"] for r in report["regions"]] == ["Ohio", "Maine"]  # Texas has nothing at all
    assert report["regions"][1]["values"]["sneakers"] == 12 and report["regions"][1]["values"]["loafers"] == 0


async def test_a_report_that_cannot_be_read_is_a_clear_error_not_a_server_crash(make_org, admin_conn, monkeypatch):
    """Anything unexpected in the answer must reach the screen as a readable message (502), never a bare 500:
    a 500 has no CORS headers, so the browser reports it as a network failure."""

    async def explore(self, keywords, location_code, time_range):
        return {"items": [{"type": "google_trends_graph", "keywords": keywords, "data": "not a list"}]}, 0.011

    monkeypatch.setattr(trends.TrendsAPI, "__init__", lambda self, client=None: None)
    monkeypatch.setattr(trends.TrendsAPI, "explore", explore)
    org_id = await make_org()
    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        with pytest.raises(HTTPException) as err:
            await research.create_report(research.ReportRequest(keywords=["dog bed"]), user, db)
    assert err.value.status_code == 502 and "read" in err.value.detail.lower()


class _Judge:
    """A stand-in model: says 'unrelated' for the searches it is told are, and remembers every question."""

    def __init__(self, unrelated=()):
        self.unrelated, self.asked = set(unrelated), []

    async def classify(self, text, taxonomy, *, multi_label=True, max_labels=None):
        from types import SimpleNamespace

        self.asked.append(text.split('"')[1])
        return SimpleNamespace(labels=["unrelated" if text.split('"')[1] in self.unrelated else "related"], confidence=0.9)


async def test_unrelated_rising_searches_are_taken_out_of_a_new_report_and_of_an_old_one_once(make_org, admin_conn, monkeypatch):
    """2026-10-13: "what time is the super bowl 2026" was listed under "slow feeder dog bowl". New reports are cleaned when they are made,
    stored ones the first time they are opened, and the cleaned list is saved so the model is asked once."""
    junk, brand, fine = "what time is the super bowl 2026", "outward hound brand", "slow feeder bowl for dogs"
    judge = _Judge(unrelated=[junk])

    async def explore(self, keywords, location_code, time_range):
        extra = {"type": "google_trends_queries_list", "keywords": keywords, "data": {
            "top": [{"query": "dog bowl", "value": 100}], "rising": [{"query": junk, "value": 15200}, {"query": brand, "value": 80}, {"query": fine, "value": 40}]}}
        return _result(keywords, [[10]] * 6, items=[extra]), 0.011

    monkeypatch.setattr(trends.TrendsAPI, "__init__", lambda self, client=None: None)
    monkeypatch.setattr(trends.TrendsAPI, "explore", explore)
    monkeypatch.setattr(research, "get_llm_client", lambda: judge)
    org_id = await make_org()
    user_id = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles LIMIT 1), $2) RETURNING id",
        org_id, f"{uuid.uuid4().hex[:8]}@test.invalid")
    user = CurrentUser(user_id=user_id, organization_id=org_id, role="client_admin")
    names = lambda response: [i["name"] for i in response.report["related_queries"]["rising"]]  # noqa: E731
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            new = await research.create_report(research.ReportRequest(keywords=["slow feeder dog bowl"]), user, db)
        assert names(new) == [brand, fine] and new.report["rising_checked"] is True and new.report["rising_dropped"] == 1
        assert sorted(judge.asked) == [brand, junk]  # "slow feeder bowl for dogs" has four of the phrase's words: not asked
        stored = await admin_conn.fetchval("SELECT report FROM research_reports WHERE id = $1", new.id)
        assert junk not in str(stored) and '"rising_checked": true' in stored

        # an old report, stored before the check existed
        old_report = {"keywords": ["dog bed"], "series": [], "summary": [], "regions": [], "related_topics": None, "related_queries": {
            "top": [], "rising": [{"name": "bed bath and beyond", "value": 900}, {"name": "dog beds for large dogs", "value": 50}]}}
        old_id = await admin_conn.fetchval(
            "INSERT INTO research_reports (organization_id, cache_key, keywords, location, time_range, report, cost_usd, requested_by) "
            "VALUES ($1, $2, to_jsonb(ARRAY['dog bed']), 'US', 'past_12_months', $3::jsonb, 0.011, $4) RETURNING id",
            org_id, uuid.uuid4().hex, json.dumps(old_report), user_id)
        judge.unrelated.add("bed bath and beyond")
        judge.asked.clear()
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            opened = await research.get_report(old_id, user, db)
        assert names(opened) == ["dog beds for large dogs"] and judge.asked == ["bed bath and beyond"]
        assert "bed bath" not in str(await admin_conn.fetchval("SELECT report FROM research_reports WHERE id = $1", old_id))  # saved
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            again = await research.get_report(old_id, user, db)
        assert names(again) == ["dog beds for large dogs"] and judge.asked == ["bed bath and beyond"]  # not asked a second time
    finally:
        await admin_conn.execute("DELETE FROM research_reports WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM users WHERE organization_id = $1", org_id)


async def test_a_failing_check_never_stops_a_report_from_being_shown(make_org, admin_conn, monkeypatch):
    def broken():
        raise RuntimeError("no model configured")

    async def explore(self, keywords, location_code, time_range):
        extra = {"type": "google_trends_queries_list", "keywords": keywords, "data": {"top": [], "rising": [{"query": "what time is the super bowl 2026", "value": 5}]}}
        return _result(keywords, [[10]] * 6, items=[extra]), 0.011

    monkeypatch.setattr(trends.TrendsAPI, "__init__", lambda self, client=None: None)
    monkeypatch.setattr(trends.TrendsAPI, "explore", explore)
    monkeypatch.setattr(research, "get_llm_client", broken)
    org_id = await make_org()
    user_id = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles LIMIT 1), $2) RETURNING id",
        org_id, f"{uuid.uuid4().hex[:8]}@test.invalid")
    user = CurrentUser(user_id=user_id, organization_id=org_id, role="client_admin")
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            response = await research.create_report(research.ReportRequest(keywords=["slow feeder dog bowl"]), user, db)
        assert len(response.report["related_queries"]["rising"]) == 1 and "rising_checked" not in response.report  # shown unchecked, asked again later
    finally:
        await admin_conn.execute("DELETE FROM research_reports WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM users WHERE organization_id = $1", org_id)
