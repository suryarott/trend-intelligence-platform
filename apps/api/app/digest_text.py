"""The weekly brief as short plain text for chat channels (Slack, WhatsApp), from the same data the digest email is rendered from
(app/tasks/reports.py). The email stays the full report; a chat message carries the decision (what to order this week, what it costs)
and a link to the Buy List.

Pure: no database, no network. Tested in tests/test_digest_text.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.price_events import money

TOP_ORDERS = 5  # orders listed by name in Slack; the rest are counted
WHATSAPP_TOP_ORDERS = 3  # a WhatsApp template parameter is one line, so fewer
_WHATSAPP_PARAM_MAX = 300  # Meta allows more; a phone screen does not


@dataclass(frozen=True)
class OrderLine:
    product: str
    action: str  # "order 1,200 now" | "order 40 by 2026-10-09"


@dataclass(frozen=True)
class Brief:
    period_start: date
    period_end: date
    order_count: int
    top_orders: tuple[OrderLine, ...]
    order_cost: str | None  # "$4,820.00 (2 have no unit cost yet)"; None when no order has a unit cost
    opportunity_count: int
    rank_move_count: int
    buy_list_url: str


def order_line(order: dict) -> OrderLine:
    """One Buy List row as "order N now" or "order N by <date>", the wording the email uses."""
    when = "now" if order["urgency"] == "now" else f"by {order['order_by']}"
    return OrderLine(product=order["product_name"], action=f"order {order['order_qty']:,} {when}")


def order_cost(orders: list[dict], currency: str | None) -> str | None:
    """What the orders cost at the client's unit costs, noting how many have no cost; None when none has one."""
    priced = [o["order_value"] for o in orders if o.get("order_value") is not None]
    if currency is None or not priced:
        return None
    missing = len(orders) - len(priced)
    note = f" ({missing} {'has' if missing == 1 else 'have'} no unit cost yet)" if missing else ""
    return f"{money(sum(priced), currency)}{note}"


def build_brief(period_start: date, period_end: date, orders: list[dict], currency: str | None, opportunity_count: int,
                rank_move_count: int, buy_list_url: str) -> Brief:
    if opportunity_count < 0 or rank_move_count < 0:
        raise ValueError("counts cannot be negative")
    return Brief(
        period_start=period_start,
        period_end=period_end,
        order_count=len(orders),
        top_orders=tuple(order_line(o) for o in orders[:TOP_ORDERS]),
        order_cost=order_cost(orders, currency),
        opportunity_count=opportunity_count,
        rank_move_count=rank_move_count,
        buy_list_url=buy_list_url,
    )


def _slack_escape(text: str) -> str:
    """Slack's mrkdwn treats &, < and > as control characters (its own docs: escape exactly these three)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n:,} {word if n == 1 else plural or word + 's'}"


def slack_text(brief: Brief) -> str:
    """The brief in Slack mrkdwn: the orders first, then the counts, then the link."""
    lines = [f"*Weekly buy brief* ({brief.period_start.isoformat()} – {brief.period_end.isoformat()})"]
    if brief.order_count:
        cost = f" · {_slack_escape(brief.order_cost)} at your unit costs" if brief.order_cost else ""
        lines.append(f"*{_plural(brief.order_count, 'order')} to place this week*{cost}")
        lines += [f"• *{_slack_escape(o.product)}* — {o.action}" for o in brief.top_orders]
        if brief.order_count > len(brief.top_orders):
            lines.append(f"…and {brief.order_count - len(brief.top_orders):,} more")
    else:
        lines.append("Nothing to order this week.")
    extras = [_plural(brief.opportunity_count, "new opportunity", "new opportunities")]
    if brief.rank_move_count:
        extras.append(_plural(brief.rank_move_count, "Amazon rank move"))
    lines.append(" · ".join(extras))
    lines.append(f"<{brief.buy_list_url}|Open your Buy List>")
    return "\n".join(lines)


def _one_line(text: str) -> str:
    """A WhatsApp template parameter may not hold a newline, a tab or more than four spaces in a row (Meta rejects the message)."""
    flat = " ".join(text.split())
    return flat if len(flat) <= _WHATSAPP_PARAM_MAX else flat[: _WHATSAPP_PARAM_MAX - 1] + "…"


def whatsapp_params(brief: Brief) -> list[str]:
    """The five body parameters of the weekly_buy_brief template, in order (docs/WHATSAPP_TEMPLATE.md). None may be empty: Meta
    rejects an empty parameter, so each has wording for the case with nothing to say."""
    urgent = ", ".join(f"{o.product} ({o.action})" for o in brief.top_orders[:WHATSAPP_TOP_ORDERS]) or "nothing this week"
    return [
        _one_line(f"{brief.order_count:,}"),
        _one_line(brief.order_cost or "not set (add unit costs in your catalogue)"),
        _one_line(urgent),
        _one_line(f"{brief.opportunity_count:,}"),
        _one_line(brief.buy_list_url),
    ]
