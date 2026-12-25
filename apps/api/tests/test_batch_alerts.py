"""Batch job alerts for the platform admins (app/batch_alerts.py rules, app/tasks/batch_alerts.py checks, app/routers/admin_alerts.py list):
what counts as a failure, a skipped paid call or a missed run; one open alert per problem that grows instead of repeating; a job that runs well
closes its alert; a reported run is never reported again; emails go out once and are retried when they fail; the daily summary; admin-only
screens; and a guard that every job the code records has a cadence."""

import json
import pathlib
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import batch_alerts as rules
from app.batch_schedule import POLLERS, SCHEDULE, UNSCHEDULED, Cadence
from app.tasks import batch_alerts as tasks

import app.worker  # noqa: F401 - loads the task modules in the order the worker does
from tests.test_switches import user_token

NOW = datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc)
TRACEBACK = "Traceback (most recent call last):\n  File \"x.py\", line 1, in run\nValueError: the feed was empty\n"


# --- the rules --------------------------------------------------------------------------------------------------------------------


def test_a_crash_is_a_failure_and_a_budget_or_switch_or_missing_key_is_a_skipped_paid_call():
    assert rules.classify_run("ok", None, {"inserted": 3}) is None
    assert rules.classify_run("running", None, None) is None
    assert rules.classify_run("failed", TRACEBACK, None) == ("job_failed", "ValueError: the feed was empty")
    assert rules.classify_run("failed", "the daily Amazon search budget is used up", None) == ("paid_skipped", "the daily Amazon search budget is used up")
    assert rules.classify_run("failed", "Apify budget reached: $18.20 of $18", None)[0] == "paid_skipped"
    assert rules.classify_run("failed", "switched off in Admin", None)[0] == "paid_skipped"
    assert rules.classify_run("failed", "amazon_snapshots_enabled but DataForSEO is not configured", None)[0] == "paid_skipped"
    assert rules.classify_run("failed", "HTTP 500 from the provider", None) == ("job_failed", "HTTP 500 from the provider")  # not a known reason: the louder kind
    assert rules.classify_run("failed", None, None) == ("job_failed", "failed without a message")
    assert rules.classify_run("ok", None, {"skipped_disabled": True, "reason": "no budget left"}) == ("paid_skipped", "no budget left")
    assert rules.classify_run("ok", None, {"skipped_disabled": True}) is None  # switched off on purpose in the environment: nothing to say
    assert rules.classify_run("failed", "x" * 900, None)[1] == "x" * 300  # a message is an excerpt


def test_a_feed_read_that_ran_but_found_sources_with_no_complete_day_is_a_failure():
    kind, message = rules.classify_run("ok", None, {"staged": 4, "stale_sources": ["search", "meta_ads"]})
    assert kind == "job_failed" and "search, meta_ads" in message and "Admin" in message
    assert rules.classify_run("ok", None, {"staged": 4, "stale_sources": []}) is None  # so the alert closes by itself


def test_a_scheduled_job_is_missed_only_after_its_cadence_and_only_if_it_has_run_before():
    last = {"detect_trends": NOW - timedelta(hours=1), "classify_news": NOW - timedelta(hours=4), "compute_lifecycle": NOW - timedelta(hours=30),
            "snapshot_forecasts": NOW - timedelta(days=7), "not_a_scheduled_job": NOW - timedelta(days=9)}
    assert {j for j, _ in rules.overdue_jobs(NOW, last)} == {"classify_news"}  # hourly, silent for 4 of the 3 allowed hours
    assert rules.overdue_jobs(NOW, {}) == []  # nothing has ever run here: nothing to compare with
    late = rules.overdue_jobs(NOW, {"snapshot_forecasts": NOW - timedelta(days=9)})
    assert late and late[0][0] == "snapshot_forecasts" and round(late[0][1]) == 216


def test_the_missed_message_hints_at_a_deliberate_switch_off_only_for_collectors_that_go_quiet_when_off():
    assert "switched off on purpose" in rules.missed_message("collect_amazon_snapshots", 40)
    assert "switched off" not in rules.missed_message("classify_news", 5) and "runs every hour" in rules.missed_message("classify_news", 5)


def test_the_summary_counts_runs_failures_and_the_cost_each_job_reports_and_leaves_quiet_pollers_out():
    summary = rules.summarize([
        ("collect_google_trends", "ok", {"inserted": 4, "cost_usd": 0.02}), ("collect_google_trends", "ok", {"cost_usd": 0.03}),
        ("collect_amazon_snapshots", "failed", None), ("classify_news", "ok", None),
        ("poll_price_checks", "ok", None), ("poll_price_checks", "ok", None), ("poll_product_enrichments", "failed", None),
        ("weird", "ok", {"cost_usd": True}), ("nested", "ok", {"google_trends": {"cost_usd": 9.0}}),  # only a job's own top-level total counts
    ])
    assert summary["jobs"]["collect_google_trends"] == {"ok": 2, "failed": 0, "cost_usd": 0.05}
    assert "poll_price_checks" not in summary["jobs"] and summary["jobs"]["poll_product_enrichments"]["failed"] == 1  # a failing poller is shown
    assert summary["jobs"]["weird"]["cost_usd"] == 0 and summary["jobs"]["nested"]["cost_usd"] == 0
    assert summary["runs"] == 9 and summary["failed"] == 2 and summary["cost_usd"] == 0.05
    text = rules.summary_text(summary, {"runs": 2, "spent_usd": 0.4})
    assert "9 job runs, 2 failed, $0.05" in text and "Upload analyses: 2 run, $0.40" in text


def test_the_summary_names_the_pilots_that_end_soon_and_those_already_past_their_end():
    pilots = [("Acme <b>", NOW + timedelta(days=3)), ("Old Co", NOW - timedelta(days=2))]
    text = rules.pilots_text(pilots, NOW)
    assert "Acme <b> ends 2026-10-11" in text and "Old Co ended 2026-10-06" in text
    page = rules.render_summary_email(rules.summarize([]), None, 0, pilots=text)
    assert "Acme &lt;b&gt; ends 2026-10-11" in page
    assert rules.pilots_text([], NOW) == "" and "Pilots" not in rules.render_summary_email(rules.summarize([]), None, 0)


async def test_the_pilots_read_for_the_summary_end_within_a_week_and_are_not_paying(admin_conn, make_org):
    names = {k: f"pilot-{k}-{uuid.uuid4().hex[:6]}" for k in ("soon", "ended", "later", "paying", "suspended")}
    ids = {k: await make_org(n) for k, n in names.items()}
    for key, days in (("soon", 3), ("ended", -2), ("later", 20), ("paying", 3), ("suspended", 3)):
        await admin_conn.execute("UPDATE organizations SET trial_ends_at = now() + make_interval(days => $2) WHERE id = $1", ids[key], days)
    await admin_conn.execute("UPDATE organizations SET plan = 'growth', billing_status = 'active' WHERE id = $1", ids["paying"])
    await admin_conn.execute("UPDATE organizations SET status = 'suspended' WHERE id = $1", ids["suspended"])
    found = {name for name, _ in await tasks._ending_pilots(datetime.now(timezone.utc))}
    assert found & set(names.values()) == {names["soon"], names["ended"]}


def test_emails_escape_what_the_jobs_say():
    out = rules.render_alerts_email([{"kind": "job_failed", "job_name": "a<b>", "message": "<script>alert(1)</script>", "count": 3}])
    assert "<script>" not in out and "&lt;script&gt;" in out and "(3 runs)" in out and "1 new batch job alert<" in out
    mail = rules.render_summary_email(rules.summarize([("a<b>", "ok", None)]), None, 1, "https://app.example.org/admin/monitoring?a=1&b=<2>")
    assert "a&lt;b&gt;" in mail and "1 open alert in" in mail
    assert 'href="https://app.example.org/admin/monitoring?a=1&amp;b=&lt;2&gt;"' in mail  # the link is escaped too
    assert "href" not in rules.render_alerts_email([{"kind": "job_failed", "job_name": "x", "message": "m", "count": 1}])  # no address: no link


def _recorded_job_names():
    """Job names the code records in job_runs: track_job("...") in the API and the forecasting engine, track_run("...") in the ingestion engine."""
    here = pathlib.Path(__file__).resolve()
    apps = next((p for p in here.parents if (p / "forecasting-engine").is_dir() and (p / "ingestion-engine").is_dir()), None)
    roots = [(apps / "api" / "app") if apps else here.parents[1] / "app"] + ([apps / "forecasting-engine" / "app", apps / "ingestion-engine" / "app"] if apps else [])
    names = set()
    for root in roots:
        for f in root.rglob("*.py"):
            names |= set(re.findall(r'track_(?:job|run)\(\s*"([a-z_]+)"', f.read_text(encoding="utf-8")))
    return names


def test_every_job_the_code_records_has_a_cadence_or_is_marked_unscheduled():
    names = _recorded_job_names()
    assert names, "no job names found: the search is broken"
    assert names - set(SCHEDULE) - UNSCHEDULED == set(), "a new job needs a line in app/batch_schedule.py"
    assert not (set(SCHEDULE) & UNSCHEDULED) and POLLERS <= UNSCHEDULED
    assert all(c.alert_after_hours > 0 for c in SCHEDULE.values())


# --- the check, against the database --------------------------------------------------------------------------------------------------


@pytest.fixture
def sent(monkeypatch):
    """Replaces the email: remembers every message and answers whether it 'went out' (set .ok = False to simulate a failure)."""
    box = type("Box", (), {"messages": [], "ok": True})()

    async def fake(subject, html):
        box.messages.append((subject, html))
        return box.ok

    monkeypatch.setattr(tasks, "_send", fake)
    return box


async def add_run(admin_conn, job, status="ok", *, minutes_ago=5, error=None, result=None):
    await admin_conn.execute(
        "INSERT INTO job_runs (job_name, started_at, finished_at, status, error_message, result_json) "
        "VALUES ($1, now() - make_interval(mins => $2), now() - make_interval(mins => $2), $3, $4, $5::jsonb)",
        job, minutes_ago, status, error, None if result is None else json.dumps(result))


async def alerts_for(admin_conn, job):
    return await admin_conn.fetch("SELECT * FROM admin_alerts WHERE job_name = $1 ORDER BY first_seen_at", job)


@pytest.fixture
async def job(admin_conn):
    name = f"zz_job_{uuid.uuid4().hex[:8]}"
    yield name
    await admin_conn.execute("DELETE FROM admin_alerts WHERE job_name = $1", name)
    await admin_conn.execute("DELETE FROM job_runs WHERE job_name = $1", name)


async def test_a_failing_job_gets_one_open_alert_that_grows_and_one_email_and_closes_when_the_job_runs_well(admin_conn, job, sent):
    for minutes in (50, 40, 30):
        await add_run(admin_conn, job, "failed", minutes_ago=minutes, error=TRACEBACK)
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert (alert["kind"], alert["count"], alert["message"]) == ("job_failed", 3, "ValueError: the feed was empty")
    assert alert["acknowledged_at"] is None and alert["resolved_at"] is None and alert["emailed_at"] is not None
    mine = [m for m in sent.messages if job in m[1]]
    assert len(mine) == 1 and "Job failed" in mine[0][1] and "(3 runs)" in mine[0][1]

    await tasks._check()  # nothing new: the same runs are not counted or emailed twice
    assert [(a["count"]) for a in await alerts_for(admin_conn, job)] == [3] and len([m for m in sent.messages if job in m[1]]) == 1

    await add_run(admin_conn, job, "failed", minutes_ago=10, error=TRACEBACK)
    await tasks._check()  # one more failure: the same alert grows, and nobody is emailed again
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["count"] == 4 and len([m for m in sent.messages if job in m[1]]) == 1

    await add_run(admin_conn, job, "ok", minutes_ago=2)
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["resolved_at"] is not None  # it closed itself


async def test_an_alert_open_for_longer_than_the_history_window_still_grows_instead_of_crashing_the_check(admin_conn, job, sent):
    """2026-11-16 to 11-20: an alert opened over HISTORY_DAYS ago was not loaded, so the next failure inserted a second open row for the
    same key, the unique index refused it, and every check crashed (no alert sent or closed in either market)."""
    await add_run(admin_conn, job, "failed", minutes_ago=30, error=TRACEBACK)
    await tasks._check()
    days = tasks.HISTORY_DAYS + 3
    await admin_conn.execute(
        "UPDATE admin_alerts SET first_seen_at = now() - make_interval(days => $2), last_seen_at = now() - make_interval(mins => 30) "
        "WHERE job_name = $1", job, days)
    await add_run(admin_conn, job, "failed", minutes_ago=5, error=TRACEBACK)
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["count"] == 2 and alert["resolved_at"] is None


async def test_an_acknowledged_alert_does_not_come_back_for_the_same_runs_but_a_new_failure_opens_a_new_one(admin_conn, job, sent):
    await add_run(admin_conn, job, "failed", minutes_ago=30, error=TRACEBACK)
    await tasks._check()
    await admin_conn.execute("UPDATE admin_alerts SET acknowledged_at = now() WHERE job_name = $1", job)
    await tasks._check()
    assert len(await alerts_for(admin_conn, job)) == 1  # the old run is not reported again
    await add_run(admin_conn, job, "failed", minutes_ago=1, error=TRACEBACK)
    await tasks._check()
    rows = await alerts_for(admin_conn, job)
    assert len(rows) == 2 and rows[1]["acknowledged_at"] is None and rows[1]["count"] == 1


async def test_a_skipped_paid_call_is_its_own_kind_with_the_reason_and_closes_when_the_job_runs_again(admin_conn, job, sent):
    await add_run(admin_conn, job, "failed", minutes_ago=20, error="the daily Amazon search budget is used up")
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert (alert["kind"], alert["message"]) == ("paid_skipped", "the daily Amazon search budget is used up")
    assert any("Paid call skipped" in m[1] and job in m[1] for m in sent.messages)
    await add_run(admin_conn, job, "ok", minutes_ago=1, result={"inserted": 5})
    await tasks._check()
    assert (await alerts_for(admin_conn, job))[0]["resolved_at"] is not None


async def test_a_task_that_returns_a_skip_with_a_reason_is_reported_and_one_without_is_not(admin_conn, job, sent):
    await add_run(admin_conn, job, "ok", minutes_ago=20, result={"skipped_disabled": True})
    await tasks._check()
    assert await alerts_for(admin_conn, job) == []
    await add_run(admin_conn, job, "ok", minutes_ago=10, result={"skipped_disabled": True, "reason": "Apify budget reached"})
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert (alert["kind"], alert["message"]) == ("paid_skipped", "Apify budget reached")


async def test_a_scheduled_job_that_stopped_is_reported_once_and_closes_when_it_starts_again(admin_conn, job, sent, monkeypatch):
    monkeypatch.setitem(SCHEDULE, job, Cadence("every hour", 3))
    await add_run(admin_conn, job, "ok", minutes_ago=60 * 5)  # last ran 5 hours ago; 3 are allowed
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["kind"] == "job_missed" and "runs every hour" in alert["message"] and alert["count"] == 1
    await tasks._check()
    assert len(await alerts_for(admin_conn, job)) == 1 and len([m for m in sent.messages if job in m[1]]) == 1  # not a second alert or email
    await add_run(admin_conn, job, "ok", minutes_ago=0)  # it starts again
    await tasks._check()
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["resolved_at"] is not None


async def test_an_acknowledged_missed_run_is_not_reported_again_for_the_same_silence(admin_conn, job, sent, monkeypatch):
    monkeypatch.setitem(SCHEDULE, job, Cadence("every hour", 3))
    await add_run(admin_conn, job, "ok", minutes_ago=60 * 5)
    await tasks._check()
    await admin_conn.execute("UPDATE admin_alerts SET acknowledged_at = now() WHERE job_name = $1", job)
    await tasks._check()
    assert len(await alerts_for(admin_conn, job)) == 1


async def test_a_job_that_ran_recently_is_not_missed_even_when_its_last_run_failed(admin_conn, job, sent, monkeypatch):
    monkeypatch.setitem(SCHEDULE, job, Cadence("every hour", 3))
    await add_run(admin_conn, job, "failed", minutes_ago=30, error=TRACEBACK)
    await tasks._check()
    assert [a["kind"] for a in await alerts_for(admin_conn, job)] == ["job_failed"]  # a failure, not a "did not run"


async def test_an_email_that_could_not_go_out_is_tried_again_on_the_next_check(admin_conn, job, sent):
    sent.ok = False
    await add_run(admin_conn, job, "failed", minutes_ago=10, error=TRACEBACK)
    await tasks._check()
    assert (await alerts_for(admin_conn, job))[0]["emailed_at"] is None  # still shown in the app
    sent.ok = True
    await tasks._check()
    assert (await alerts_for(admin_conn, job))[0]["emailed_at"] is not None
    assert len([m for m in sent.messages if job in m[1]]) == 2  # the failed attempt and the one that went out


async def test_an_open_alert_nobody_acknowledged_is_emailed_again_a_day_later_and_not_before(admin_conn, job, sent):
    await add_run(admin_conn, job, "failed", minutes_ago=10, error=TRACEBACK)
    await tasks._check()
    assert len([m for m in sent.messages if job in m[1]]) == 1
    await admin_conn.execute("UPDATE admin_alerts SET emailed_at = now() - interval '23 hours', last_seen_at = now() - interval '23 hours' "
                             "WHERE job_name = $1", job)
    await tasks._check()  # under a day since the email: quiet
    assert len([m for m in sent.messages if job in m[1]]) == 1
    await admin_conn.execute("UPDATE admin_alerts SET emailed_at = now() - interval '25 hours' WHERE job_name = $1", job)
    await tasks._check()  # a day on and still open, though its last failure is older than the retry window: emailed again
    mine = [m for m in sent.messages if job in m[1]]
    assert len(mine) == 2 and "still open" in mine[1][0].lower()  # other open alerts may share the email
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["emailed_at"] > datetime.now(timezone.utc) - timedelta(minutes=5)

    await admin_conn.execute("UPDATE admin_alerts SET emailed_at = now() - interval '25 hours', acknowledged_at = now() WHERE job_name = $1", job)
    await tasks._check()  # acknowledged: no more reminders
    assert len([m for m in sent.messages if job in m[1]]) == 2


async def test_a_run_left_running_by_a_dead_worker_is_closed_as_failed_and_reported(admin_conn, job, sent):
    for hours in (7, 1):
        await admin_conn.execute(
            "INSERT INTO job_runs (job_name, started_at, status) VALUES ($1, now() - make_interval(hours => $2), 'running')", job, hours)
    result = await tasks._check()
    assert result["stuck_closed"] >= 1
    rows = await admin_conn.fetch("SELECT status, error_message, finished_at FROM job_runs WHERE job_name = $1 ORDER BY started_at", job)
    assert [r["status"] for r in rows] == ["failed", "running"]  # an hour is not stuck
    assert rows[0]["error_message"] == tasks.STUCK_MESSAGE and rows[0]["finished_at"] is not None
    (alert,) = await alerts_for(admin_conn, job)
    assert alert["kind"] == "job_failed" and "did not finish within 6 hours" in alert["message"]


def test_an_alert_closes_when_quiet_for_three_days_or_twice_its_jobs_cadence():
    assert tasks.quiet_for("llm_daily_limit") == tasks.quiet_for(None) == timedelta(hours=72)  # not a job, or not scheduled
    assert tasks.quiet_for("detect_trends") == timedelta(hours=72)  # every 30 minutes: the 3-day floor
    assert tasks.quiet_for("snapshot_forecasts") == timedelta(hours=2 * 8 * 24)  # weekly: a failing week is not "quiet"


async def test_an_alert_that_stopped_happening_closes_by_itself_without_an_ok_run(admin_conn, job, sent):
    """The LLM-limit alerts of 2026-11-19 were still open, and in the first daily reminders, on 2026-12-08: the "job" never runs ok."""
    for i, days in enumerate((4, 2)):
        await admin_conn.execute(
            "INSERT INTO admin_alerts (kind, alert_key, job_name, message, first_seen_at, last_seen_at, emailed_at) "
            "VALUES ('paid_skipped', $1, $2, 'budget used up', now() - make_interval(days => $3 + 5), "
            "now() - make_interval(days => $3), now() - make_interval(days => $3))", f"paid_skipped:{job}:{i}", job, days)
    await tasks._check()
    rows = await alerts_for(admin_conn, job)
    assert [r["resolved_at"] is not None for r in rows] == [True, False]  # 4 days quiet: closed; 2 days: still open
    mine = [m for m in sent.messages if job in m[1]]
    assert mine and all("budget used up" in m[1] for m in mine)  # only the open one is reminded


async def test_the_daily_summary_is_stored_born_acknowledged_emailed_once_and_not_repeated(admin_conn, job, sent, monkeypatch):
    async def spend():
        return {"runs": 2, "spent_usd": 0.4}

    monkeypatch.setattr(tasks, "_analysis_spend", spend)
    today = datetime.now(timezone.utc).date().isoformat()
    await admin_conn.execute("DELETE FROM admin_alerts WHERE alert_key = $1", f"daily_summary:{today}")
    await add_run(admin_conn, job, "ok", minutes_ago=30, result={"cost_usd": 0.12})
    await add_run(admin_conn, job, "failed", minutes_ago=20, error=TRACEBACK)
    try:
        out = await tasks._summary()
        assert out["emailed"] is True
        row = await admin_conn.fetchrow("SELECT * FROM admin_alerts WHERE alert_key = $1", f"daily_summary:{today}")
        details = json.loads(row["details"])
        assert row["kind"] == "daily_summary" and row["acknowledged_at"] is not None and row["emailed_at"] is not None
        assert details["summary"]["jobs"][job] == {"ok": 1, "failed": 1, "cost_usd": 0.12} and details["analyses"]["spent_usd"] == 0.4
        assert "Upload analyses: 2 run, $0.40" in row["message"]
        subject, html = sent.messages[-1]
        assert subject == "[Nexsys] Batch jobs: the last 24 hours" and job in html
        assert (await tasks._summary()) == {"skipped": "already sent today"} and len(sent.messages) == 1
    finally:
        await admin_conn.execute("DELETE FROM admin_alerts WHERE alert_key = $1", f"daily_summary:{today}")


async def test_the_admins_to_email_are_the_active_platform_admins_only(admin_conn, make_org):
    org = await make_org()
    admin_id, _ = await user_token(admin_conn, org, "platform_admin")
    super_id, _ = await user_token(admin_conn, org, "super_admin")
    client_id, _ = await user_token(admin_conn, org, "client_admin")
    gone_id, _ = await user_token(admin_conn, org, "platform_admin")
    await admin_conn.execute("UPDATE users SET status = 'inactive' WHERE id = $1", gone_id)
    emails = {i: await admin_conn.fetchval("SELECT email FROM users WHERE id = $1", i) for i in (admin_id, super_id, client_id, gone_id)}
    found = set(await tasks._admin_emails())
    assert emails[admin_id] in found and emails[super_id] in found
    assert emails[client_id] not in found and emails[gone_id] not in found


# --- the screens -----------------------------------------------------------------------------------------------------------------------


async def test_only_platform_admins_see_and_acknowledge_alerts_and_it_is_audited(admin_conn, make_org, asgi_app, job):
    org = await make_org()
    _, client_token = await user_token(admin_conn, org, "client_admin")
    admin_id, admin_token = await user_token(admin_conn, org, "platform_admin")
    ids = [await admin_conn.fetchval(
        "INSERT INTO admin_alerts (kind, alert_key, job_name, message) VALUES ($1, $2, $3, $4) RETURNING id", kind, f"{kind}:{job}:{i}", job, f"message {i}")
        for i, kind in enumerate(("job_failed", "paid_skipped"))]
    summary_id = await admin_conn.fetchval(
        "INSERT INTO admin_alerts (kind, alert_key, job_name, message, acknowledged_at) VALUES ('daily_summary', $1, NULL, 'summary', now()) RETURNING id", f"daily_summary:{job}")
    headers = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.get("/admin/alerts", headers=headers(client_token))).status_code == 403
            assert (await client.post(f"/admin/alerts/{ids[0]}/acknowledge", headers=headers(client_token))).status_code == 403
            body = (await client.get("/admin/alerts", headers=headers(admin_token))).json()
            open_mine = {a["id"] for a in body["open"] if a["job_name"] == job}
            assert open_mine == {str(i) for i in ids} and any(a["id"] == str(summary_id) and a["state"] == "info" for a in body["recent"])
            ack = await client.post(f"/admin/alerts/{ids[0]}/acknowledge", headers=headers(admin_token))
            assert ack.status_code == 200 and ack.json()["state"] == "acknowledged"
            assert (await client.post(f"/admin/alerts/{summary_id}/acknowledge", headers=headers(admin_token))).status_code == 404  # summaries are not alerts
            assert (await client.post(f"/admin/alerts/{uuid.uuid4()}/acknowledge", headers=headers(admin_token))).status_code == 404
            body = (await client.get("/admin/alerts", headers=headers(admin_token))).json()
            assert {a["id"] for a in body["open"] if a["job_name"] == job} == {str(ids[1])} and any(a["id"] == str(ids[0]) and a["state"] == "acknowledged" for a in body["recent"])
            assert (await client.post("/admin/alerts/acknowledge-all", headers=headers(admin_token))).json()["acknowledged"] >= 1
            assert [a for a in (await client.get("/admin/alerts", headers=headers(admin_token))).json()["open"] if a["job_name"] == job] == []
        assert await admin_conn.fetchval("SELECT count(*) FROM audit_logs WHERE actor_user_id = $1 AND action LIKE 'alert.acknowledge%'", admin_id) == 2
    finally:
        await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", admin_id)
        await admin_conn.execute("UPDATE admin_alerts SET acknowledged_by = NULL WHERE acknowledged_by = $1", admin_id)


async def test_the_job_list_says_how_often_a_job_should_run_and_whether_it_is_overdue(admin_conn, make_org, asgi_app, job, monkeypatch):
    monkeypatch.setitem(SCHEDULE, job, Cadence("every hour", 3))
    org = await make_org()
    admin_id, token = await user_token(admin_conn, org, "platform_admin")
    await add_run(admin_conn, job, "ok", minutes_ago=60 * 5)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        row = next(j for j in (await client.get("/admin/jobs", headers={"Authorization": f"Bearer {token}"})).json() if j["job_name"] == job)
        assert (row["expected"], row["overdue"]) == ("every hour", True)
        await add_run(admin_conn, job, "ok", minutes_ago=1)
        row = next(j for j in (await client.get("/admin/jobs", headers={"Authorization": f"Bearer {token}"})).json() if j["job_name"] == job)
        assert row["overdue"] is False
        monkeypatch.delitem(SCHEDULE, job)
        row = next(j for j in (await client.get("/admin/jobs", headers={"Authorization": f"Bearer {token}"})).json() if j["job_name"] == job)
        assert (row["expected"], row["overdue"]) == (None, False)  # a job started on demand has no cadence
