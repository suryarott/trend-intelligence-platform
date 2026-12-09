"""Celery task: send_scheduled_reports (§32, §27.14) — "Per client cadence
(default weekly) -> Opportunities in period -> Render report -> PDF/HTML
report, email sent."

Only 'weekly' cadence is acted on (ScheduledReport.cadence's other
possible values aren't interpreted yet — see that column's comment).
`format` is honestly 'html': no PDF-rendering library is wired, so the
"PDF/HTML" in the job's own description is read as "HTML, not PDF, this
sprint" rather than faked. Email delivery is real as of 2026-09-24 (via
Resend, app/email.py) once configured — the report is genuinely rendered
and stored either way; `email_status` reflects whichever actually
happened, same honest-outcome pattern as app/tasks/alerts.py.
"""

from __future__ import annotations

import asyncio
import html
import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from sqlalchemy import select

from app.db import fresh_worker_session, set_tenant
from app.digest_delivery import deliver_all
from app.digest_text import Brief, build_brief
from app.email import EmailDeliveryError, EmailNotConfiguredError, app_url, org_notification_recipients, send_email
from app.jobs import track_job
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import GeneratedReport, Opportunity, Product, ScheduledReport, TrackedKeyword, Trend, TrendRelevanceScore
from app.outcome_ledger import scored_rows
from app.outcomes import accuracy_record
from app.rank_tracking import EMAIL_GAP_DAYS, EMAIL_MOVE, ListingRank, listing_ranks, readable_phrases
from app.org_status import active_organization_ids
from app.routers.discovery import discovery_for_client
from app.price_events import money
from app.routers.forecasting import buy_list_for_client, org_currency, stock_worth
from app.routers.news import news_for_client
from app.worker import celery_app

logger = logging.getLogger(__name__)

_PERIOD_DAYS = 7
_NEWS_IN_DIGEST = 5
_RISING_IN_DIGEST = 6
_ORDERS_IN_DIGEST = 10
_RISING_PER_PHRASE = 2  # one phrase with many rising searches cannot fill the section


@celery_app.task(name="app.tasks.reports.send_scheduled_reports_task")
def send_scheduled_reports_task() -> dict:
    return asyncio.run(_send_all())


@track_job("send_scheduled_reports")
async def _send_all() -> dict:
    now = datetime.now(timezone.utc)
    async with fresh_worker_session() as db:
        schedules = (
            (await db.execute(select(ScheduledReport).where(
                ScheduledReport.active.is_(True), ScheduledReport.organization_id.in_(active_organization_ids())
            ))).scalars().all()
        )

    sent, skipped = 0, 0
    for schedule in schedules:
        # Weekly cadence, due once >=6 days since the last send (or never
        # sent) AND today matches the configured day_of_week — "Per client
        # cadence" read literally: a schedule set for Mondays only fires
        # on a Monday run of this job, not "whenever 7 days have passed".
        due_by_day = now.weekday() == schedule.day_of_week
        due_by_recency = schedule.last_sent_at is None or (now - schedule.last_sent_at) >= timedelta(days=6)
        if schedule.cadence != "weekly" or not (due_by_day and due_by_recency):
            skipped += 1
            continue
        await _generate_and_record(schedule.organization_id, schedule.id)
        async with fresh_worker_session() as db:
            await set_tenant(db, str(schedule.organization_id))
            row = await db.get(ScheduledReport, schedule.id)
            row.last_sent_at = now
            await db.commit()
        sent += 1

    return {"schedules": len(schedules), "sent": sent, "skipped_not_due": skipped}


async def generate_report_now(organization_id: uuid.UUID | str) -> GeneratedReport:
    """§27.14's on-demand path — a client generating a report without
    waiting for the next scheduled cycle (POST /reports/generate). Shares
    the exact same rendering as the scheduled job; the only difference is
    what triggered it.
    """
    return await _generate_and_record(organization_id, scheduled_report_id=None)


async def _generate_and_record(organization_id: uuid.UUID | str, scheduled_report_id: uuid.UUID | None) -> GeneratedReport:
    org_uuid = organization_id if isinstance(organization_id, uuid.UUID) else uuid.UUID(str(organization_id))
    period_end = datetime.now(timezone.utc)
    period_start = period_end - timedelta(days=_PERIOD_DAYS)

    async with fresh_worker_session() as db:
        await set_tenant(db, str(org_uuid))
        rows = await _opportunity_rows(db, period_start)
        news = await _news_section(db, period_start)
        rising = await _rising_section(db)
        orders = await _orders_section(db)
        moves = await _ranks_section(db)
        record = await _record_section(db)
        worth = await _worth_section(db, org_uuid)
        content = _render_html(period_start, period_end, rows, news, rising, orders, moves, record, worth)
        email_status = await _send_report_email(db, org_uuid, content)
        brief = _brief(period_start, period_end, orders, worth, len(rows), len(moves))
        # Chat goes out on the schedule only: "Make one now" must not post to a team channel or pay for a WhatsApp message on every
        # click (the Reports page has "Send test" for that).
        channel_status = await deliver_all(db, brief) if scheduled_report_id is not None else None
        report = GeneratedReport(
            organization_id=org_uuid,
            scheduled_report_id=scheduled_report_id,
            period_start=period_start,
            period_end=period_end,
            format="html",
            content=content,
            email_status=email_status,
            channel_status=channel_status,
        )
        db.add(report)
        await db.commit()
        return report


async def current_brief(organization_id: uuid.UUID) -> Brief:
    """The brief as it would go out now, for the Reports page's "Send test": the same sections the weekly job reads."""
    period_end = datetime.now(timezone.utc)
    period_start = period_end - timedelta(days=_PERIOD_DAYS)
    async with fresh_worker_session() as db:
        await set_tenant(db, str(organization_id))
        rows = await _opportunity_rows(db, period_start)
        orders = await _orders_section(db)
        moves = await _ranks_section(db)
        worth = await _worth_section(db, organization_id)
    return _brief(period_start, period_end, orders, worth, len(rows), len(moves))


def _brief(period_start: datetime, period_end: datetime, orders: list[dict], worth: dict | None, opportunity_count: int,
           rank_move_count: int) -> Brief:
    return build_brief(period_start.date(), period_end.date(), orders, worth["currency"] if worth else None, opportunity_count,
                       rank_move_count, app_url("/buy-list"))


async def _opportunity_rows(db, period_start: datetime) -> list:
    """(opportunity, trend name, opportunity score, confidence) created since period_start and still open, best first."""
    return (
        await db.execute(
            select(Opportunity, Trend.name, TrendRelevanceScore.opportunity, TrendRelevanceScore.confidence)
            .join(Trend, Trend.id == Opportunity.trend_id)
            .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
            .where(Opportunity.created_at >= period_start, Opportunity.status.not_in(("dismissed", "expired")))
            .order_by(TrendRelevanceScore.opportunity.desc())
        )
    ).all()


async def _send_report_email(db, organization_id: uuid.UUID, content: str) -> str:
    """Returns 'sent' or 'failed' — never raises, same "one bad delivery
    doesn't block the rest of the pipeline" convention as
    app/tasks/alerts.py's webhook branch.
    """
    recipients = await org_notification_recipients(db, organization_id, "email_reports")
    if not recipients:
        return "failed"
    try:
        await send_email(recipients, subject="Your Trend Intelligence Digest", html=content)
        return "sent"
    except (EmailNotConfiguredError, EmailDeliveryError):
        return "failed"


async def _news_section(db, period_start: datetime) -> list:
    """This week's headlines that name the client's products or cover a category they sell in. The
    section is an extra: a failure here (inside a savepoint, so the session stays usable) leaves it out."""
    try:
        async with db.begin_nested():
            articles = await news_for_client(db)
    except Exception:  # noqa: BLE001 — never block the digest on an optional section
        logger.exception("digest: news section left out")
        return []
    return [a for a in articles if a.for_you and a.published_at >= period_start][:_NEWS_IN_DIGEST]


async def _rising_section(db) -> list[tuple]:
    """(phrase, kind, search) for the strongest rising searches under the client's phrases. A search that shares
    no word with the phrase is mostly a brand or store, so it stays on the Discover page and out of the email."""
    try:
        async with db.begin_nested():
            found = await discovery_for_client(db)
    except Exception:  # noqa: BLE001
        logger.exception("digest: rising searches section left out")
        return []
    picks = [(d.phrase, d.kind, s) for d in found.phrases for s in [s for s in d.searches if s.shares_words][:_RISING_PER_PHRASE]]
    return sorted(picks, key=lambda p: -p[2].growth_pct)[:_RISING_IN_DIGEST]


async def _orders_section(db) -> list[dict]:
    """The Buy List's orders due now or this week (it is already sorted most urgent first), the same rows the client
    sees on the page, overrides included; the email lists the first _ORDERS_IN_DIGEST and totals them all by supplier. An extra like the
    others: a failure leaves it out."""
    try:
        async with db.begin_nested():
            items = await buy_list_for_client(db, include_all=False)
    except Exception:  # noqa: BLE001
        logger.exception("digest: orders section left out")
        return []
    return [i for i in items if i["urgency"] in ("now", "this_week")]


async def _worth_section(db, organization_id: uuid.UUID) -> dict | None:
    """The organization's currency and what its stock is worth at cost (app/routers/forecasting.py stock_worth): the values in
    the orders section need the currency too. An extra like the others: a failure leaves the values out."""
    try:
        async with db.begin_nested():
            return {"currency": await org_currency(db, organization_id), **await stock_worth(db, datetime.now(timezone.utc).date())}
    except Exception:  # noqa: BLE001
        logger.exception("digest: stock values left out")
        return None


async def _ranks_section(db) -> list[tuple[str, ListingRank]]:
    """(phrase, rank) for the client's Amazon listings that moved EMAIL_MOVE places or more since about a week ago, or dropped out of the
    results, biggest move first. An extra like the others: a failure leaves it out."""
    try:
        async with db.begin_nested():
            phrases: dict[str, list] = {}
            own = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
            for p in own:
                if phrase := search_keyword(p):
                    phrases.setdefault(phrase, []).append(p)
            # and the phrases the client tracks in the rank tracker, when they are among its own read phrases (app/rank_tracking.py)
            readable, by_id = await readable_phrases(db), {p.id: p for p in own}
            for t in (await db.execute(select(TrackedKeyword))).scalars().all():
                if t.phrase in readable and t.product_id in by_id and by_id[t.product_id] not in phrases.setdefault(t.phrase, []):
                    phrases[t.phrase].append(by_id[t.product_id])
            found = await listing_ranks(db, phrases, gap_days=EMAIL_GAP_DAYS)
    except Exception:  # noqa: BLE001
        logger.exception("digest: rank moves section left out")
        return []
    moves = [(ph, r) for ph, ranks in found.items() for r in ranks
             if (r.change is not None and abs(r.change) >= EMAIL_MOVE) or (r.rank is None and r.rank_before is not None)]
    return sorted(moves, key=lambda m: -abs(m[1].change if m[1].change is not None else m[1].depth))


async def _record_section(db) -> dict | None:
    """The client's own accuracy record (app/outcomes.py accuracy_record), only once it rests on enough orders. An extra like the
    others: a failure leaves it out."""
    try:
        async with db.begin_nested():
            today = datetime.now(timezone.utc).date()
            record = accuracy_record(*await scored_rows(db, today - timedelta(weeks=26), today - timedelta(weeks=52)))
    except Exception:  # noqa: BLE001
        logger.exception("digest: accuracy record left out")
        return None
    return record if record["ready"] else None


def _record_text(r: dict) -> str:
    text = (f"Over the last {r['weeks']} weeks, {r['right_sized']} of the {r['judged']} restock quantities we suggested were about right "
            f"(within {r['tolerance_pct']}% of what you needed).")
    if r["improvement_pct"]:
        text += f" Our sales forecasts missed {r['improvement_pct']}% less than a plain 4-week average."
    return text


def _rank_text(r: ListingRank) -> str:
    if r.rank is None:
        return f"dropped out of the top {r.depth} (was #{r.rank_before})"
    return f"{'up' if r.change > 0 else 'down'} {abs(r.change)} places to #{r.rank} (was #{r.rank_before})"


def _growth_text(pct: int) -> str:
    return "5,000%+" if pct >= 5000 else f"{pct:,}%"  # Google's "Breakout" is more than 5000%


def _link(url: str, text: str) -> str:
    """A publisher's link as typed in its feed: only http(s) becomes a link, anything else stays plain text."""
    label = html.escape(text)
    return f'<a href="{html.escape(url, quote=True)}">{label}</a>' if urlsplit(url).scheme.lower() in ("http", "https") else label


def _open(path: str, text: str) -> str:
    return f'<p><a href="{html.escape(app_url(path), quote=True)}">{html.escape(text)}</a></p>'


def _stale_stock_line(orders: list[dict]) -> str:
    """A warning when some of these orders rest on a stock count over a week old (app/stock.py): their quantities may be off."""
    stale = sum(1 for o in orders if o.get("stock_stale"))
    if not stale:
        return ""
    whose = "1 of these orders rests" if stale == 1 else f"{stale} of these orders rest"
    return (f"<p><small>{whose} on a stock count over a week old, so the quantity may be off. Update stock in your catalogue, "
            "or connect Shopify to update it every day.</small></p>")


def _order_value_line(orders: list[dict], currency: str | None) -> str:
    """"These orders cost $4,820.00 at your unit costs (2 have no unit cost yet)."; nothing when none has a cost."""
    priced = [o["order_value"] for o in orders if o.get("order_value") is not None]
    if currency is None or not priced:
        return ""
    missing = len(orders) - len(priced)
    note = f" ({missing} {'has' if missing == 1 else 'have'} no unit cost yet)" if missing else ""
    return f"<p>These orders cost <strong>{html.escape(money(sum(priced), currency))}</strong> at your unit costs{note}.</p>"


def _worth_line(worth: dict | None) -> str:
    """"Your stock on hand is worth $12,400.00 at cost, plus $3,100.00 on order." with a note on products that have no cost."""
    if not worth or not (worth["stock_value"] or worth["on_order_value"]):
        return ""
    text = f"Your stock on hand is worth {money(worth['stock_value'], worth['currency'])} at cost"
    if worth["on_order_value"]:
        text += f", plus {money(worth['on_order_value'], worth['currency'])} on order"
    missing = worth["stock_without_cost"]
    if missing:
        text += f" ({missing} product{'' if missing == 1 else 's'} with stock {'has' if missing == 1 else 'have'} no unit cost yet, so not counted)"
    return f"<p><small>{html.escape(text)}.</small></p>"


def _supplier_lines(orders: list[dict], currency: str | None = None) -> str:
    """One line per supplier ("Acme: 4 orders, 1,250 units, $3,200.00"), each linked to that supplier's orders; nothing when no order
    has a supplier. The value is the orders with a unit cost (a floor when some have none)."""
    if not any(o.get("supplier") for o in orders):
        return ""
    by: dict[str, list[dict]] = {}
    for o in orders:
        by.setdefault(o.get("supplier") or "", []).append(o)
    lines = "".join(
        f'<li><a href="{html.escape(app_url("/buy-list?" + urlencode({"supplier": name})), quote=True)}">{html.escape(name or "No supplier set")}</a>: '
        f"{len(group)} order{'' if len(group) == 1 else 's'}, {sum(o['order_qty'] for o in group):,} units"
        f"{_group_value(group, currency)}</li>"
        for name, group in sorted(by.items(), key=lambda kv: (kv[0] == "", kv[0].lower()))
    )
    return f"<p><strong>By supplier</strong></p><ul>{lines}</ul>"


def _group_value(group: list[dict], currency: str | None) -> str:
    priced = [o["order_value"] for o in group if o.get("order_value") is not None]
    return f", {html.escape(money(sum(priced), currency))}" if currency and priced else ""


def _render_html(period_start: datetime, period_end: datetime, rows: list, news: list = (), rising: list = (), orders: list = (), moves: list = (),
                 record: dict | None = None, worth: dict | None = None) -> str:
    currency = worth["currency"] if worth else None
    if not rows:
        body = "<p>No new opportunities in this period.</p>"
    else:
        items = "".join(
            f"<li><strong>{html.escape(trend_name)}</strong> — "
            f"{opp.action.replace('_', ' ')} "
            f"(Opportunity {round(opportunity_score) if opportunity_score is not None else '—'}, "
            f"Confidence {round(confidence_score) if confidence_score is not None else '—'})</li>"
            for opp, trend_name, opportunity_score, confidence_score in rows
        )
        body = f"<ul>{items}</ul>"

    sections = ""
    if orders:
        items = "".join(
            f"<li><strong>{html.escape(i['product_name'])}</strong> — order {i['order_qty']:,} "
            f"{'now' if i['urgency'] == 'now' else 'by ' + i['order_by']}. <small>{html.escape(i['why'])}</small></li>"
            for i in orders[:_ORDERS_IN_DIGEST]
        )
        more = f"<p>…and {len(orders) - _ORDERS_IN_DIGEST} more.</p>" if len(orders) > _ORDERS_IN_DIGEST else ""
        sections += f"<h2>Orders to place this week</h2><ul>{items}</ul>{more}{_order_value_line(orders, currency)}{_stale_stock_line(orders)}{_supplier_lines(orders, currency)}"
        sections += f"{_worth_line(worth)}{_open('/buy-list', 'Open your Buy List')}"
    elif _worth_line(worth):
        sections += _worth_line(worth)
    if record:
        sections += f"<p><small>{html.escape(_record_text(record))}</small></p>"
    if moves:
        items = "".join(f"<li><strong>{html.escape(r.product)}</strong> under “{html.escape(ph)}”: {_rank_text(r)}</li>" for ph, r in moves)
        sections += f"<h2>Your Amazon ranks moved</h2><ul>{items}</ul>{_open('/keywords', 'See your ranks on Keywords')}"
    sections += f"<h2>New opportunities</h2>{body}{_open('/opportunities', 'Open your opportunities')}"
    if rising:
        items = "".join(
            f"<li><strong>{html.escape(s.query)}</strong> — up {_growth_text(s.growth_pct)} on Google, "
            f"next to “{html.escape(phrase)}”{' (a market idea, not in your catalogue)' if kind == 'idea' else ''}</li>"
            for phrase, kind, s in rising
        )
        sections += (
            f"<h2>Searches rising next to your products</h2><ul>{items}</ul>"
            "<p><small>Google’s own growth figures for the last 14 days, not sales forecasts.</small></p>"
            f"{_open('/discover', 'See them all on Discover')}"
        )
    if news:
        items = "".join(
            f"<li>{_link(a.url, a.title)} <small>— {html.escape(a.source)}</small></li>" for a in news
        )
        sections += f"<h2>In the news for your catalogue</h2><ul>{items}</ul>{_open('/news', 'More on the News page')}"

    return (
        f"<h1>Trend Intelligence Digest</h1>"
        f"<p>{period_start.date().isoformat()} – {period_end.date().isoformat()}</p>"
        f"{sections}"
    )
