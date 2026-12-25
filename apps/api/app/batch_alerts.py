"""What the platform admins are told about the batch jobs: the rules (pure functions on plain values, no database) and the emails.

A run of a job (a `job_runs` row, written by the API's track_job and by the two engines) is one of:
  ok                  nothing to say
  failed, traceback   job_failed: the job crashed; the last line of the traceback is the message
  failed, a reason    paid_skipped when the reason is about a budget, a switch or a missing key (the engines record "enabled but cannot run"
                      as a failed run with the reason as its error); otherwise job_failed with the text
  ok with a reason    paid_skipped (a task that returned skipped_disabled with a reason)
  ok, stale_sources   job_failed: the scraper feed was read, but these sources have had no complete day for days
A job that has not started at all for longer than its cadence allows (app/batch_schedule.py) is job_missed.

The wording of the reasons the engines and tasks use is matched by SKIP_WORDS; a reason that does not match is reported as a failure, which
is the louder of the two mistakes.
"""

from __future__ import annotations

import html
import re
from datetime import datetime

from app.batch_schedule import POLLERS, SCHEDULE

SKIP_WORDS = re.compile(r"budget|not configured|credential|api key|switched off|disabled|used up|missing", re.IGNORECASE)
KIND_LABEL = {
    "job_failed": "Job failed",
    "job_missed": "Job did not run",
    "paid_skipped": "Paid call skipped",
    "daily_summary": "Daily summary",
}


def _last_line(text: str) -> str:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    return (lines[-1] if lines else "failed without a message")[:300]


def classify_run(status: str, error: str | None, result: dict | None) -> tuple[str, str] | None:
    """(kind, message) when this run is worth an alert, else None."""
    if status == "failed":
        text = (error or "").strip()
        if "Traceback" in text:
            return "job_failed", _last_line(text)
        if SKIP_WORDS.search(text):
            return "paid_skipped", text[:300]
        return "job_failed", text[:300] or "failed without a message"
    if status == "ok" and isinstance(result, dict) and result.get("skipped_disabled") and result.get("reason"):
        return "paid_skipped", str(result["reason"])[:300]
    if status == "ok" and isinstance(result, dict) and result.get("stale_sources"):  # collect_scrape_feed (ingestion engine)
        return "job_failed", (f"no complete day in the last 3 days from the product scraper for: {', '.join(result['stale_sources'])}. "
                              "Check the scraper and the S3 read permission, or switch the source off in Admin, Sources.")[:300]
    return None


def overdue_jobs(now: datetime, last_started: dict[str, datetime]) -> list[tuple[str, float]]:
    """[(job, hours since its last run)] for scheduled jobs that have run before but not for longer than their cadence allows."""
    out = []
    for name, cadence in SCHEDULE.items():
        last = last_started.get(name)
        if last is None:
            continue  # never ran here: a new job, or one that is off; there is nothing to compare with
        hours = (now - last).total_seconds() / 3600
        if hours > cadence.alert_after_hours:
            out.append((name, hours))
    return out


def missed_message(job: str, hours: float) -> str:
    cadence = SCHEDULE[job]
    text = f"{job} runs {cadence.every} but has not run for {hours:.0f} hours."
    if cadence.silent_when_off:
        text += " If it was switched off on purpose, acknowledge this."
    return text


def summarize(runs: list[tuple[str, str, dict | None]]) -> dict:
    """runs: [(job_name, status, result_json)] of the last 24 hours. {jobs: {name: {ok, failed, cost_usd}}, runs, failed, cost_usd}. The cost is
    the top-level `cost_usd` a job reports in its own result (the sum of what it paid for that run); a job that reports none adds nothing.
    Pollers that run every minute are left out unless one failed."""
    jobs: dict[str, dict] = {}
    for name, status, result in runs:
        row = jobs.setdefault(name, {"ok": 0, "failed": 0, "cost_usd": 0.0})
        row["failed" if status == "failed" else "ok"] += 1
        cost = result.get("cost_usd") if isinstance(result, dict) else None
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            row["cost_usd"] += float(cost)
    shown = {n: {**r, "cost_usd": round(r["cost_usd"], 4)} for n, r in sorted(jobs.items()) if not (n in POLLERS and r["failed"] == 0)}
    return {
        "jobs": shown,
        "runs": sum(r["ok"] + r["failed"] for r in jobs.values()),
        "failed": sum(r["failed"] for r in jobs.values()),
        "cost_usd": round(sum(r["cost_usd"] for r in jobs.values()), 4),
    }


def summary_text(summary: dict, analyses: dict | None = None) -> str:
    text = f"Last 24 hours: {summary['runs']} job runs, {summary['failed']} failed, ${summary['cost_usd']:.2f} paid by the collectors and refreshes."
    if analyses and analyses.get("runs"):
        text += f" Upload analyses: {analyses['runs']} run, ${analyses['spent_usd']:.2f}."
    return text


def pilots_text(pilots: list[tuple[str, datetime]], now: datetime) -> str:
    """One sentence naming the pilots near or past their end: [(organisation, end)]."""
    if not pilots:
        return ""
    return "Pilots: " + "; ".join(f"{name} {'ended' if end <= now else 'ends'} {end:%Y-%m-%d}" for name, end in pilots) + ". Change a plan or an end date in Admin, Clients."


def _open_link(url: str | None) -> str:
    return f'<p><a href="{html.escape(url, quote=True)}">Open Admin &rarr; Monitoring</a></p>' if url else ""


def render_alerts_email(alerts: list[dict], monitoring_url: str | None = None) -> str:
    """alerts: [{kind, job_name, message, count}] new since the last email."""
    rows = "".join(
        f"<li><strong>{html.escape(KIND_LABEL.get(a['kind'], a['kind']))}</strong>: {html.escape(a['job_name'] or '')} &mdash; "
        f"{html.escape(a['message'])}{f' ({a['count']} runs)' if a['count'] > 1 else ''}</li>"
        for a in alerts
    )
    return (
        f"<h1>{len(alerts)} new batch job alert{'s' if len(alerts) != 1 else ''}</h1><ul>{rows}</ul>"
        f"<p>Acknowledge them in Admin &rarr; Monitoring. An alert closes by itself when the job next runs well.</p>{_open_link(monitoring_url)}"
    )


def render_summary_email(summary: dict, analyses: dict | None, open_alerts: int, monitoring_url: str | None = None, pilots: str = "") -> str:
    rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{r['ok']}</td><td>{r['failed']}</td><td>${r['cost_usd']:.4f}</td></tr>"
        for name, r in summary["jobs"].items()
    )
    return (
        "<h1>Batch jobs: the last 24 hours</h1>"
        f"<p>{html.escape(summary_text(summary, analyses))}</p>"
        f"{f'<p>{html.escape(pilots)}</p>' if pilots else ''}"
        f"<p>{open_alerts} open alert{'s' if open_alerts != 1 else ''} in Admin &rarr; Monitoring.</p>"
        "<table border='1' cellpadding='4' cellspacing='0'><tr><th>Job</th><th>Ran ok</th><th>Failed</th><th>Paid</th></tr>"
        f"{rows}</table>"
        "<p><small>The cost is what each job reports for itself; some paid calls (for example price searches) are not in it.</small></p>"
        f"{_open_link(monitoring_url)}"
    )
