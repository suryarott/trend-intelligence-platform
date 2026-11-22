"""The weekly brief for chat channels: orders lead, Slack control characters are escaped, and no WhatsApp parameter is empty or
spans lines (Meta rejects both)."""

from datetime import date

import pytest

from app import digest_text as dt

START, END = date(2026, 11, 16), date(2026, 11, 23)
URL = "https://app.example.org/buy-list"


def order(name, qty, urgency="this_week", order_by="2026-11-27", value=None):
    return {"product_name": name, "order_qty": qty, "urgency": urgency, "order_by": order_by, "order_value": value}


def brief(orders=(), currency="USD", opportunities=0, moves=0):
    return dt.build_brief(START, END, list(orders), currency, opportunities, moves, URL)


def test_an_order_reads_now_or_by_its_date():
    assert dt.order_line(order("Mat", 1200, urgency="now")).action == "order 1,200 now"
    assert dt.order_line(order("Block", 40)).action == "order 40 by 2026-11-27"


def test_the_cost_counts_orders_without_a_unit_cost_and_is_none_when_nothing_is_priced():
    assert dt.order_cost([order("A", 1, value=100.0), order("B", 1, value=20.5), order("C", 1)], "USD") == "$120.50 (1 has no unit cost yet)"
    assert dt.order_cost([order("A", 1)], "USD") is None
    assert dt.order_cost([order("A", 1, value=5.0)], None) is None


def test_negative_counts_are_refused():
    with pytest.raises(ValueError):
        brief(opportunities=-1)


def test_slack_lists_the_first_orders_counts_the_rest_and_links_the_buy_list():
    text = dt.slack_text(brief([order(f"P{i}", 10, value=1.0) for i in range(7)], opportunities=1, moves=2))
    assert text.splitlines()[0] == "*Weekly buy brief* (2026-11-16 – 2026-11-23)"
    assert "*7 orders to place this week* · $7.00 at your unit costs" in text
    assert "• *P4* — order 10 by 2026-11-27" in text and "P5" not in text and "…and 2 more" in text
    assert "1 new opportunity · 2 Amazon rank moves" in text
    assert text.endswith(f"<{URL}|Open your Buy List>")


def test_slack_escapes_its_control_characters_in_product_names():
    text = dt.slack_text(brief([order("<!channel> Bat & Ball", 1)]))
    assert "&lt;!channel&gt; Bat &amp; Ball" in text and "<!channel>" not in text


def test_slack_says_so_when_there_is_nothing_to_order():
    text = dt.slack_text(brief(opportunities=3))
    assert "Nothing to order this week." in text and "3 new opportunities" in text and "rank move" not in text


def test_whatsapp_has_five_single_line_parameters_none_empty():
    params = dt.whatsapp_params(brief([order("Yoga\nmat", 1200, urgency="now", value=50.0), order("Bat", 3)], currency="INR", opportunities=2))
    assert params[0] == "2"
    assert params[1].endswith("(1 has no unit cost yet)")
    assert params[2] == "Yoga mat (order 1,200 now), Bat (order 3 by 2026-11-27)"
    assert params[3] == "2" and params[4] == URL
    empty = dt.whatsapp_params(brief())
    assert all(p and "\n" not in p for p in empty)
    assert empty[1].startswith("not set") and empty[2] == "nothing this week"


def test_a_long_whatsapp_parameter_is_cut():
    params = dt.whatsapp_params(brief([order("x" * 400, 1)]))
    assert len(params[2]) == 300 and params[2].endswith("…")
