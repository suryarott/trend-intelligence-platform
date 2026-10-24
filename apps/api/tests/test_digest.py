"""Weekly digest: besides opportunities it lists the rising searches under the client's phrases and this
week's headlines for their catalogue, each section only when it has something, a failing section never
blocks the email, and publisher text and links cannot inject markup."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.tasks import reports
from tests.test_discovery import add_product, add_signal

START = datetime(2026, 10, 1, tzinfo=timezone.utc)
END = START + timedelta(days=7)


def search(query, growth, shares=True):
    return SimpleNamespace(query=query, growth_pct=growth, shares_words=shares)


def article(title, url="https://e.com/a", source="Retail Dive"):
    return SimpleNamespace(title=title, url=url, source=source)


def test_an_empty_week_says_so_and_has_no_extra_sections():
    out = reports._render_html(START, END, [])
    assert "No new opportunities in this period." in out
    assert "Searches rising" not in out and "In the news" not in out


def order(name, qty, urgency="this_week", order_by="2026-10-09", why="Routine reorder at your normal rate.", supplier=None):
    return {"product_name": name, "order_qty": qty, "urgency": urgency, "order_by": order_by, "why": why, "supplier": supplier}


def test_orders_are_totalled_by_supplier_and_each_line_opens_that_suppliers_list():
    orders = [order("Bat", 300, supplier="Acme & Co"), order("Gloves", 50, supplier="Acme & Co"), order("Ball", 1000, supplier="Zeta"), order("Pads", 20)]
    out = reports._render_html(START, END, [], orders=orders)
    assert "Acme &amp; Co</a>: 2 orders, 350 units" in out and "Zeta</a>: 1 order, 1,000 units" in out
    assert "No supplier set</a>: 1 order, 20 units" in out
    assert out.index("Acme &amp; Co") < out.index("Zeta") < out.index("No supplier set")
    assert "/buy-list?supplier=Acme+%26+Co" in out
    assert "By supplier" not in reports._render_html(START, END, [], orders=[order("Bat", 3)])  # no supplier anywhere: no breakdown


def test_the_email_lists_ten_orders_and_counts_the_rest():
    out = reports._render_html(START, END, [], orders=[order(f"P{i}", 1) for i in range(13)])
    assert "P9" in out and "P10" not in out and "and 3 more" in out


def test_this_weeks_orders_lead_the_email_escaped_and_linked_to_the_buy_list():
    out = reports._render_html(START, END, [], orders=[order("<b>Mat</b>", 1200, urgency="now", order_by="2026-10-01"), order("Block", 40)])
    assert out.index("Orders to place this week") < out.index("New opportunities")
    assert "order 1,200 now" in out and "order 40 by 2026-10-09" in out
    assert "&lt;b&gt;Mat&lt;/b&gt;" in out and "<b>Mat</b>" not in out
    assert "/buy-list" in out
    assert "Orders to place" not in reports._render_html(START, END, [])


def test_rising_searches_and_news_get_their_own_sections():
    out = reports._render_html(START, END, [],
                               news=[article("Dog beds boom")],
                               rising=[("yoga mat", "product", search("best eco friendly yoga mat", 4250)),
                                       ("creatine", "idea", search("creatine gummies", 9000))])
    assert "up 4,250% on Google, next to “yoga mat”" in out
    assert "up 5,000%+ on Google, next to “creatine” (a market idea, not in your catalogue)" in out
    assert '<a href="https://e.com/a">Dog beds boom</a> <small>— Retail Dive</small>' in out
    assert out.index("Searches rising") < out.index("In the news")


def test_each_section_links_into_the_app_and_the_address_comes_from_the_setting(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "web_app_url", "https://app.example.org/")
    out = reports._render_html(START, END, [], news=[article("Dog beds boom")], rising=[("yoga mat", "product", search("eco yoga mat", 200))])
    for path in ("opportunities", "discover", "news"):
        assert f'<a href="https://app.example.org/{path}">' in out
    monkeypatch.setattr(settings, "web_app_url", "")
    monkeypatch.setattr(settings, "cors_allowed_origins", "https://app.trendintel.org,http://localhost:3000")
    assert '<a href="https://app.trendintel.org/discover">' in reports._render_html(START, END, [], rising=[("a", "product", search("b", 1))])


def test_publisher_text_is_escaped_and_only_web_links_become_links():
    out = reports._render_html(START, END, [],
                               news=[article("<script>alert(1)</script>", url="javascript:alert(1)", source="<b>x</b>")],
                               rising=[("a<b>", "product", search("<img src=x>", 100))])
    assert "<script>" not in out and "<img" not in out and "<b>" not in out
    assert "javascript:" not in out and "<a href=\"javascript" not in out  # the unsafe link stays plain text


class Savepoint:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False


class FakeDb:  # _rising_section only opens a savepoint on it; the reader is patched
    def begin_nested(self):
        return Savepoint()


async def test_a_search_with_no_word_of_the_phrase_is_left_out_of_the_email(monkeypatch):
    found = SimpleNamespace(phrases=[SimpleNamespace(phrase="dog bowl", kind="product",
                                                     searches=[search("petco", 200, shares=False), search("raised dog bowl", 100), search("slow dog bowl", 90), search("big dog bowl", 80)])])

    async def fake(_db):
        return found

    monkeypatch.setattr(reports, "discovery_for_client", fake)
    picks = await reports._rising_section(FakeDb())
    assert [s.query for _, _, s in picks] == ["raised dog bowl", "slow dog bowl"]  # no brand, at most 2 per phrase


async def test_the_stored_digest_holds_this_clients_rising_searches_and_news_only(admin_conn, make_org):
    tag = uuid.uuid4().hex[:6]
    mine, other = await make_org(), await make_org()
    phrase = f"yoga mat {tag}"
    await add_product(admin_conn, mine, phrase, name="Cork Yoga Mat")
    await add_product(admin_conn, other, f"cricket bat {tag}")
    await add_signal(admin_conn, tag, phrase, f"best eco friendly yoga mat {tag}", 300)
    await add_signal(admin_conn, tag, f"cricket bat {tag}", f"junior cricket bat {tag}", 90)
    source = f"News {tag}"
    for title, days in ((f"{phrase} sales surge", 1), (f"{phrase} old story", 20), (f"Cricket bat {tag} rules", 1)):
        await admin_conn.execute(
            "INSERT INTO news_articles (source, title, url, published_at) VALUES ($1, $2, $3, now() - make_interval(days => $4))",
            source, title, f"https://e.com/{tag}/{abs(hash(title))}", days)
    try:
        report = await reports.generate_report_now(mine)
        assert f"best eco friendly yoga mat {tag}" in report.content
        assert f"{phrase} sales surge" in report.content
        assert f"{phrase} old story" not in report.content  # outside the week
        assert "cricket" not in report.content.lower()  # the other client's phrase and headline
        assert report.email_status == "failed"  # no recipients: nothing was sent, and it says so
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"disc-{tag}-%")
        await admin_conn.execute("DELETE FROM news_articles WHERE source = $1", source)


async def test_a_failing_section_does_not_stop_the_digest(admin_conn, make_org, monkeypatch):
    org = await make_org()
    await add_product(admin_conn, org, f"yoga mat {uuid.uuid4().hex[:6]}")

    async def boom(_db):
        raise RuntimeError("section broke")

    monkeypatch.setattr(reports, "news_for_client", boom)
    monkeypatch.setattr(reports, "discovery_for_client", boom)
    monkeypatch.setattr(reports, "buy_list_for_client", lambda _db, include_all: boom(_db))
    report = await reports.generate_report_now(org)
    assert "No new opportunities in this period." in report.content
    assert "In the news" not in report.content and "Searches rising" not in report.content
    assert "Orders to place" not in report.content
