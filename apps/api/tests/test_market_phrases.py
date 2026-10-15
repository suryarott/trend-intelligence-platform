"""A search phrase for each Best Sellers chart product (app/tasks/market_phrases.py), so its virality is measured: named once by the AI,
kept while it charts, dropped after 30 days off the charts, and used by the upside list and the virality task."""

import uuid

import pytest

from app.tasks import market_phrases as task
from app.tasks import phrase_virality as virality_task


class FakeLLM:
    def __init__(self, fail=()):
        self.asked, self.fail = [], set(fail)

    async def extract_attributes(self, text):
        self.asked.append(text)
        if text in self.fail:
            raise RuntimeError("model down")
        return {"search_query": [text.split()[-2].lower() + " " + text.split()[-1].lower()]}

    async def score_novelty(self, name):
        return 0.5

    async def classify(self, *a, **k):
        raise RuntimeError("not needed")


@pytest.fixture
async def charts(admin_conn, monkeypatch):
    tag = uuid.uuid4().hex[:4].upper()
    llm = FakeLLM(fail={f"Broken Item {tag}"})
    monkeypatch.setattr(task, "get_llm_client", lambda: llm)
    await admin_conn.execute("DELETE FROM collector_industries")
    await admin_conn.execute("INSERT INTO collector_industries (industry) VALUES ('Home Goods & Furniture')")
    asins = [f"T{tag}{i:05d}" for i in range(3)]
    for asin, title, industry in [(asins[0], f"Amazon Basics Velvet Hangers", "Home Goods & Furniture"),
                                  (asins[1], f"Broken Item {tag}", "Home Goods & Furniture"),
                                  (asins[2], "Lego Star Wars Set", "Toys & Games")]:  # an industry nobody chose
        await admin_conn.execute(
            "INSERT INTO amazon_bestseller_snapshots (captured_on, marketplace, list_key, list_label, industry, rank, asin, title) "
            "VALUES (current_date, 'com', $1, 'Chart', $2, 1, $3, $4)", f"k-{tag}-{industry[:4]}", industry, asin, title)
    yield type("C", (), {"asins": asins, "llm": llm})
    await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE asin = ANY($1)", asins)
    await admin_conn.execute("DELETE FROM market_product_phrases WHERE asin LIKE $1", f"T{tag}%")
    await admin_conn.execute("DELETE FROM collector_industries")


async def test_each_chart_product_of_a_chosen_industry_is_named_once_and_a_failed_name_is_tried_again(charts, admin_conn):
    out = await task.name_chart_products()
    assert out["named"] == 1 and out["new"] == 2  # the toy chart's industry was not chosen; the broken one failed
    rows = dict(await admin_conn.fetch("SELECT asin, phrase FROM market_product_phrases WHERE asin = ANY($1)", charts.asins))
    assert rows == {charts.asins[0]: "velvet hangers"}
    charts.llm.asked.clear()
    await task.name_chart_products()
    assert charts.llm.asked == [f"Broken Item {charts.asins[0][1:5]}"]  # only the one without a name is asked again


async def test_a_product_off_every_chart_for_thirty_days_is_dropped(charts, admin_conn):
    await admin_conn.execute("INSERT INTO market_product_phrases (asin, phrase, last_seen_on) VALUES ($1, 'old thing', current_date - 31)", f"T{charts.asins[0][1:5]}OLD99")
    await task.name_chart_products()
    assert await admin_conn.fetchval("SELECT count(*) FROM market_product_phrases WHERE asin = $1", f"T{charts.asins[0][1:5]}OLD99") == 0
    assert await admin_conn.fetchval("SELECT last_seen_on = current_date FROM market_product_phrases WHERE asin = $1", charts.asins[0])


async def test_a_named_product_still_on_a_chart_is_kept_however_long_ago_it_was_named(charts, admin_conn):
    await admin_conn.execute("INSERT INTO market_product_phrases (asin, phrase, last_seen_on) VALUES ($1, 'velvet hangers', current_date - 40)", charts.asins[0])
    await task.name_chart_products()
    assert await admin_conn.fetchval("SELECT last_seen_on = current_date FROM market_product_phrases WHERE asin = $1", charts.asins[0])
    assert "Amazon Basics Velvet Hangers" not in charts.llm.asked  # not named again


async def test_the_virality_task_scores_the_chart_phrases_too_and_keeps_them(charts, admin_conn, monkeypatch):
    monkeypatch.setattr(virality_task, "get_llm_client", lambda: charts.llm)
    await task.name_chart_products()
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    try:
        out = await virality_task.compute_phrase_virality()
        assert out["computed"] >= 1
        assert await admin_conn.fetchval("SELECT count(*) FROM phrase_virality WHERE phrase = 'velvet hangers'") == 1
    finally:
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase = 'velvet hangers'")
