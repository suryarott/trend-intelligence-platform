"""Products with upside in the client's industries (app/upside.py): fees and margin, percentiles, the three parts and the score, where
candidates come from, the client's own supplier cost, the CSV and the weekly picks."""

import csv
import io
import json
import uuid

import pytest

from app import upside
from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import upside as upside_router
from app.tasks.upside_picks import record_upside_picks


@pytest.mark.parametrize("price, fee", [(9.99, 3.50), (10.0, 4.50), (19.99, 4.50), (20.0, 5.50), (49.99, 5.50), (50.0, 7.50), (400.0, 7.50)])
def test_fulfilment_fee_by_price_band(price, fee):
    assert upside.fulfilment_fee(price, "US") == fee


def test_india_fees_are_in_rupees_not_the_us_dollar_bands():
    """A Rs 499 item was charged a "7.50" fulfilment fee (the US band above $50), overstating every India margin."""
    assert [upside.fulfilment_fee(p, "IN") for p in (199.0, 499.0, 999.0, 2499.0)] == [60.0, 70.0, 85.0, 110.0]


def test_unit_margin_is_price_less_referral_fulfilment_and_supplier_cost():
    assert upside.unit_margin(40.0, 12.0) == 40 - 6 - 5.50 - 12  # 16.5
    assert upside.unit_margin(8.0, 2.4) == round(8 - 1.2 - 3.5 - 2.4, 2)  # 0.9: cheap items keep little after fees


def test_percentiles_share_ties_and_skip_unknowns():
    assert upside.percentiles({"a": 1, "b": 2, "c": 3, "d": None}) == {"a": 100 / 6, "b": 50.0, "c": 500 / 6}
    assert upside.percentiles({"a": 5, "b": 5}) == {"a": 50.0, "b": 50.0}
    assert upside.percentiles({"a": 7}) == {"a": 50.0}
    assert upside.percentiles({}) == {}


async def add_product(admin_conn, org, phrase, name, status):
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, 'manual', $3, $4::jsonb)",
        org, name, status, json.dumps({"search_query": [phrase]}))


async def add_listing(admin_conn, phrase, asin, days_ago, bought, reviews, price=20.0):
    await admin_conn.execute(
        "INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, title, price, rating, reviews, bought_past_month) "
        "VALUES (current_date - $3::int, $1, $2, 1, $7, $6, 4.5, $5, $4)", phrase, asin, days_ago, bought, reviews, price, f"Listing {asin}")


async def add_chart_row(admin_conn, list_key, industry, asin, rank, days_ago, price=30.0):
    await admin_conn.execute(
        "INSERT INTO amazon_bestseller_snapshots (captured_on, marketplace, list_key, list_label, industry, rank, asin, title, price, rating, reviews) "
        "VALUES (current_date - $6::int, 'com', $1, $2, $3, $4, $5, $7, $8, 4.6, 100)",
        list_key, f"Chart {list_key}", industry, rank, asin, days_ago, f"Chart item {asin}", price)


def user(org):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin")


async def read(org):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await upside_router.upside(user(org), db)


@pytest.fixture
async def market(admin_conn, make_org):
    """Two clients; client A sells "dog bed" and has the market idea "slow feeder bowl" in Pet Supplies, client B is in Toys & Games."""
    tag = uuid.uuid4().hex[:4].upper()
    a, b = await make_org(), await make_org()
    await admin_conn.execute("UPDATE organizations SET industries = $2 WHERE id = $1", a, ["Pet Supplies"])
    await admin_conn.execute("UPDATE organizations SET industries = $2 WHERE id = $1", b, ["Toys & Games"])
    idea, own = f"slow feeder bowl {tag.lower()}", f"dog bed {tag.lower()}"  # phrases are lower case; ASINs upper
    await add_product(admin_conn, a, own, "Dog Bed", "active")
    await add_product(admin_conn, a, idea, "Slow feeder bowl", "watchlist")
    asins = {k: f"T{tag}{k}".ljust(10, "0")[:10] for k in ("FAST", "SLOW", "OWN", "CHRT", "TOYS")}
    await add_listing(admin_conn, idea, asins["FAST"], 7, 1000, 100)
    await add_listing(admin_conn, idea, asins["FAST"], 0, 4000, 170)  # sales x4, 10 reviews a day
    await add_listing(admin_conn, idea, asins["SLOW"], 7, 2000, 500)
    await add_listing(admin_conn, idea, asins["SLOW"], 0, 2000, 507)
    await add_listing(admin_conn, own, asins["OWN"], 0, 9000, 900)  # under the client's own product: their catalogue's market, not a lead
    lk = f"pet-{tag}"
    await add_chart_row(admin_conn, lk, "Pet Supplies", asins["CHRT"], 2, 0)
    await add_chart_row(admin_conn, lk, "Pet Supplies", asins["CHRT"], 9, 7)  # climbed 7 places
    await add_chart_row(admin_conn, lk, "Pet Supplies", asins["FAST"], 5, 0, price=20.0)
    await add_chart_row(admin_conn, lk, "Pet Supplies", asins["FAST"], 8, 7, price=20.0)  # on the chart a week ago too: not new
    await add_chart_row(admin_conn, f"toys-{tag}", "Toys & Games", asins["TOYS"], 1, 0)
    yield {"a": a, "b": b, "asins": asins, "chart": f"Chart {lk}"}
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE asin = ANY($1)", list(asins.values()))
    await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE asin = ANY($1)", list(asins.values()))


async def test_candidates_come_from_the_industries_charts_and_the_market_ideas_listings(market):
    out = await read(market["a"])
    by = {i.asin: i for i in out.items}
    asins = market["asins"]
    assert set(by) == {asins["FAST"], asins["SLOW"], asins["CHRT"]}  # not the toy chart (other industry), not the own product's listing
    fast, chart = by[asins["FAST"]], by[asins["CHRT"]]
    assert fast.bought_past_month == 4000 and fast.bought_before == 1000 and fast.reviews_per_day == 10.0 and fast.chart_rank == 5
    assert (chart.chart, chart.chart_rank, chart.chart_change, chart.bought_past_month, chart.monthly_upside) == (market["chart"], 2, 7, None, None)
    assert {i.asin for i in (await read(market["b"])).items} == {asins["TOYS"]}


async def test_the_score_is_sales_speed_and_virality_halves_with_a_missing_part_counted_as_average_and_returns_shown_not_scored(market):
    out = await read(market["a"])
    by = {i.asin: i for i in out.items}
    fast, slow, chart = (by[market["asins"][k]] for k in ("FAST", "SLOW", "CHRT"))
    assert fast.score > slow.score  # selling more, gaining reviews, on a chart
    for item in out.items:
        parts = [item.sales_speed, item.virality]
        assert item.score == round(sum(50 if p is None else p for p in parts) / 2)  # est. returns is not in it
        assert item.parts_used == sum(p is not None for p in parts)
    assert chart.returns is None and chart.virality is None and chart.parts_used == 1  # no sales figure and no social data
    assert fast.returns is not None  # returns are still worked out and shown
    assert [i.score for i in out.items] == sorted((i.score for i in out.items), reverse=True)
    # returns: 30% supplier cost by default, fees by price band
    assert (fast.price, fast.supplier_cost, fast.referral_fee, fast.fulfilment_fee) == (20.0, 6.0, 3.0, 5.5)  # 30% of the price
    assert fast.unit_margin == 5.5 and fast.monthly_upside == 5.5 * 4000


async def test_the_csv_lists_every_item_with_its_inputs_and_quotes_formula_like_titles(market, admin_conn):
    await admin_conn.execute("UPDATE amazon_bestseller_snapshots SET title = '=HYPERLINK(1)' WHERE asin = $1", market["asins"]["CHRT"])
    async with fresh_worker_session() as db:
        await set_tenant(db, market["a"])
        response = await upside_router.upside_csv(user(market["a"]), db)
    rows = list(csv.DictReader(io.StringIO(response.body.decode())))
    assert len(rows) == 3 and {"score", "monthly_upside", "supplier_cost", "social_growth_pct"} <= set(rows[0])
    assert next(r for r in rows if r["asin"] == market["asins"]["CHRT"])["title"] == "'=HYPERLINK(1)"


async def test_the_weekly_picks_keep_what_the_list_showed_once_per_week(market, admin_conn):
    first = await record_upside_picks()
    again = await record_upside_picks()
    assert first["recorded"] >= 3 and again["recorded"] == 0  # the same week adds nothing
    rows = await admin_conn.fetch("SELECT asin, position, score, parts FROM upside_picks WHERE organization_id = $1 ORDER BY position", market["a"])
    assert [r["position"] for r in rows] == list(range(1, len(rows) + 1))
    assert set(json.loads(rows[0]["parts"])) >= {"sales_speed", "virality", "returns", "monthly_upside"}


async def test_an_org_without_industries_still_gets_its_market_ideas(market, admin_conn):
    await admin_conn.execute("UPDATE organizations SET industries = '{}' WHERE id = $1", market["a"])
    out = await read(market["a"])
    assert out.industries == [] and market["asins"]["CHRT"] not in {i.asin for i in out.items}
    assert market["asins"]["FAST"] in {i.asin for i in out.items}


async def test_colour_and_size_variants_of_one_product_show_once(market, admin_conn):
    idea = (await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", market["asins"]["FAST"]))
    variant = market["asins"]["FAST"][:-1] + "V"
    await admin_conn.execute(
        "INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, title, price, rating, reviews, bought_past_month) "
        "SELECT captured_on, phrase, $2, rank, $4, price, rating, reviews, bought_past_month / 2 FROM amazon_listing_snapshots "
        "WHERE asin = $1 AND phrase = $3", market["asins"]["FAST"], variant, idea, f"Chart item {market['asins']['FAST']}")  # Amazon often gives variants the parent's title
    try:
        asins = [i.asin for i in (await read(market["a"])).items]
        assert len({market["asins"]["FAST"], variant} & set(asins)) == 1  # same reviews, same first words: one family, one card (the higher score)
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE asin = $1", variant)


def test_mentions_need_every_word_of_the_phrase():
    posts = [("ana", "My new SLOW feeder bowl!"), ("ben", "slow cooker and a bowl"), ("ana", "slow feeder bowl again"), ("cy", "Slow-feeder bowl")]
    assert upside.mentions("slow feeder bowl", posts) == ["ana", "cy"]
    assert upside.mentions("", posts) == []


async def test_tracked_creators_posting_about_the_idea_raise_its_virality(market, admin_conn):
    asins = market["asins"]
    phrase = await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", asins["FAST"])
    before = {i.asin: i for i in (await read(market["a"])).items}
    assert before[asins["FAST"]].creator_mentions is None  # no tracking posts at all yet: no data, not zero
    tag = uuid.uuid4().hex[:6]
    for handle, text, version in [("zzana", f"TikTok: loving this {phrase}!", "creator-tracking-2026-10-14"),
                                  ("zzben", f"TikTok: my {phrase} review", "creator-tracking-2026-10-14"),
                                  ("zzcy", f"TikTok: {phrase}", "v1-other")]:  # a phrase search, not a tracked creator
        await admin_conn.execute(
            "INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, query, query_set_version) VALUES ('apify_tiktok', $1, $2, 'en', false, $3, $4)",
            f"zzcr-{tag}-{handle}", text, handle, version)
    try:
        after = {i.asin: i for i in (await read(market["a"])).items}
        fast = after[asins["FAST"]]
        assert (fast.creator_mentions, fast.mentioned_by) == (2, ["zzana", "zzben"])
        assert after[asins["CHRT"]].creator_mentions is None  # its title names no phrase
        assert fast.virality == before[asins["FAST"]].virality  # shown as evidence: not part of the virality formula
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"zzcr-{tag}-%")


async def test_every_card_carries_the_measurements_its_parts_are_averaged_from(market):
    for item in (await read(market["a"])).items:
        assert [(m.part, m.name) for m in item.breakdown] == [(p, n) for p, names in upside.PARTS.items() for n in names]
        for part in ("sales_speed", "returns"):  # averaged ranks; virality is the formula (its own test)
            known = [m.percentile for m in item.breakdown if m.part == part and m.percentile is not None]
            # the part is the rounded mean of its measurements' unrounded percentiles: within one point of the rounded ones' mean
            assert (getattr(item, part) is None) == (not known)
            if known:
                assert abs(getattr(item, part) - sum(known) / len(known)) <= 1
            assert all((m.value is None) == (m.percentile is None) for m in item.breakdown if m.part != "virality")
    fast = next(i for i in (await read(market["a"])).items if i.asin == market["asins"]["FAST"])
    bought = next(m for m in fast.breakdown if m.name == "bought")
    assert (bought.value, bought.part) == (4000, "sales_speed")


@pytest.mark.parametrize("kw, stage", [
    (dict(new_on_chart=True, sales_growth=-0.5), "New"),
    (dict(new_in_search=True), "New"),
    (dict(sales_growth=-0.25), "Fading"),
    (dict(chart_change=-5), "Fading"),
    (dict(sales_growth=0.25), "Rising"),
    (dict(sales_growth=0.19, chart_change=5), "Rising"),
    (dict(sales_growth=0.0, hashtag_growth=12.0), "Rising"),
    (dict(sales_growth=0.05, previous_stage="Rising"), "Peaking"),
    (dict(sales_growth=0.05, previous_stage="Steady"), "Steady"),
    (dict(chart_change=4), "Steady"),
    (dict(), "Not enough data"),
    (dict(hashtag_growth=3.0), "Not enough data"),
])
def test_lifecycle_stage(kw, stage):
    args = dict(sales_growth=None, chart_change=None, new_on_chart=False, new_in_search=False, hashtag_growth=None, previous_stage=None) | kw
    got, why = upside.lifecycle(**args)
    assert got == stage and why


@pytest.mark.parametrize("args, result", [
    ((1000, 1300, None, None), "rose"), ((1000, 1200, 5, 30), "rose"),  # sales decide when both figures exist
    ((1000, 1100, None, None), "held"), ((1000, 800, None, None), "fell"),
    ((None, None, 10, 4), "rose"), ((None, None, 10, 12), "held"), ((None, None, 10, 15), "fell"),
    ((None, None, 10, None), "gone"), ((1000, None, None, None), "no_data"), ((None, 500, None, None), "no_data"),
])
def test_outcome_after_28_days(args, result):
    assert upside.outcome(*args) == result


async def test_each_card_has_a_lifecycle_stage_with_its_reason(market, admin_conn):
    idea = await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", market["asins"]["FAST"])
    newcomer = market["asins"]["SLOW"][:-1] + "N"
    await add_listing(admin_conn, idea, newcomer, 0, 500, 3)  # only in today's results; the phrase was searched a week ago too
    try:
        by = {i.asin: i for i in (await read(market["a"])).items}
        a = market["asins"]
        assert (by[a["FAST"]].stage, by[a["FAST"]].stage_reason) == ("Rising", "monthly sales +300%")
        assert by[a["SLOW"]].stage == "Steady"
        assert (by[a["CHRT"]].stage, by[a["CHRT"]].stage_reason) == ("Rising", "up 7 places on the chart")
        assert (by[newcomer].stage, by[newcomer].stage_reason) == ("New", "newly in the Amazon search results")
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE asin = $1", newcomer)


async def test_a_product_rising_last_week_and_flat_now_is_peaking(market, admin_conn):
    slow = market["asins"]["SLOW"]
    await admin_conn.execute(
        "INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts) "
        "VALUES ($1, current_date - 7 - extract(isodow FROM current_date)::int + 1, $2, 'x', 1, 70, '{\"stage\": \"Rising\"}')", market["a"], slow)
    try:
        assert next(i for i in (await read(market["a"])).items if i.asin == slow).stage == "Peaking"
    finally:
        await admin_conn.execute("DELETE FROM upside_picks WHERE organization_id = $1", market["a"])


async def test_picks_28_days_old_are_checked_once_against_fresh_snapshots_and_summarised(market, admin_conn):
    from app.tasks.upside_picks import check_upside_picks

    org, a = market["a"], market["asins"]
    picks = [  # asin, score, bought then, chart rank then
        (a["FAST"], 90, 1000, None),  # now 4,000 (fresh listing) -> rose
        (a["SLOW"], 40, 2500, None),  # now 2,000 -> fell
        (a["CHRT"], 80, None, 9),  # now #2 on its chart -> rose
        ("TZZZZGONE0", 30, None, 3),  # not on the chart now -> gone
        ("TZZZZNONE0", 20, None, None),  # nothing to compare -> no_data
    ]
    for asin, score, bought, rank in picks:
        await admin_conn.execute(
            "INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts, bought_past_month, chart_rank) "
            "VALUES ($1, current_date - 35, $2, $6, 1, $3, '{}', $4, $5)", org, asin, score, bought, rank, f"pick {asin}")
    await admin_conn.execute(  # a recent pick: not due yet
        "INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts) VALUES ($1, current_date - 7, 'TZZZZRCNT0', 'r', 1, 50, '{}')", org)
    try:
        first = await check_upside_picks()
        assert first["checked"] >= 5 and (await check_upside_picks())["checked"] == 0  # once only
        got = dict(await admin_conn.fetch("SELECT asin, outcome FROM upside_picks WHERE organization_id = $1 AND checked_on IS NOT NULL", org))
        assert got == {a["FAST"]: "rose", a["SLOW"]: "fell", a["CHRT"]: "rose", "TZZZZGONE0": "gone", "TZZZZNONE0": "no_data"}
        assert await admin_conn.fetchval("SELECT bought_after FROM upside_picks WHERE asin = $1 AND organization_id = $2", a["FAST"], org) == 4000
        assert await admin_conn.fetchval("SELECT checked_on FROM upside_picks WHERE asin = 'TZZZZRCNT0'") is None
        summary = (await read(org)).checks
        assert (summary.checked, summary.rose, summary.fell, summary.gone, summary.held, summary.enough) == (4, 2, 1, 1, 0, False)  # no_data not counted
        assert (summary.top_rose_pct, summary.bottom_rose_pct) == (100.0, 0.0)  # top third (score 90) rose; bottom third (30) went
    finally:
        await admin_conn.execute("DELETE FROM upside_picks WHERE organization_id = $1", org)


async def test_only_last_weeks_pick_counts_for_peaking_not_this_weeks(market, admin_conn):
    slow = market["asins"]["SLOW"]
    await admin_conn.execute(  # recorded this week (Monday): it is the same week, not the week before
        "INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts) "
        "VALUES ($1, current_date - extract(isodow FROM current_date)::int + 1, $2, 'x', 1, 70, '{\"stage\": \"Rising\"}')", market["a"], slow)
    try:
        assert next(i for i in (await read(market["a"])).items if i.asin == slow).stage == "Steady"
    finally:
        await admin_conn.execute("DELETE FROM upside_picks WHERE organization_id = $1", market["a"])


async def test_the_check_reads_only_each_charts_newest_snapshot(market, admin_conn):
    from app.tasks.upside_picks import check_upside_picks

    org, lk = market["a"], (await admin_conn.fetchval("SELECT list_key FROM amazon_bestseller_snapshots WHERE asin = $1 LIMIT 1", market["asins"]["CHRT"]))
    dropped = "TZZZZDROP0"
    await add_chart_row(admin_conn, lk, "Pet Supplies", dropped, 4, 3)  # on the chart 3 days ago, not in today's snapshot of it
    await admin_conn.execute(
        "INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts, chart_rank) VALUES ($1, current_date - 35, $2, 'd', 1, 60, '{}', 3)",
        org, dropped)
    try:
        await check_upside_picks()
        assert await admin_conn.fetchval("SELECT outcome FROM upside_picks WHERE asin = $1 AND organization_id = $2", dropped, org) == "gone"
    finally:
        await admin_conn.execute("DELETE FROM upside_picks WHERE organization_id = $1", org)
        await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE asin = $1", dropped)


async def test_without_any_fresh_chart_snapshot_a_chart_pick_is_no_data_not_gone(admin_conn, make_org):
    from app.tasks.upside_picks import check_upside_picks

    assert await admin_conn.fetchval("SELECT count(*) FROM amazon_bestseller_snapshots WHERE captured_on >= current_date - 7") == 0
    org = await make_org()
    await admin_conn.execute(
        "INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts, chart_rank) VALUES ($1, current_date - 35, 'TZZZZSTAL0', 's', 1, 60, '{}', 3)", org)
    try:
        await check_upside_picks()
        assert await admin_conn.fetchval("SELECT outcome FROM upside_picks WHERE organization_id = $1", org) == "no_data"
    finally:
        await admin_conn.execute("DELETE FROM upside_picks WHERE organization_id = $1", org)


def test_a_chart_title_borrows_the_most_specific_phrase_it_contains():
    phrases = {"cat litter", "clumping cat litter", "dog bed", "litter"}
    assert upside.phrase_in_title("Dr. Elsey's Ultra Unscented Clumping Clay Cat Litter, 40 lb", phrases) == "clumping cat litter"  # every word, any order
    assert upside.phrase_in_title("Tidy Cats Lightweight Cat Litter", phrases) == "cat litter"
    assert upside.phrase_in_title("Orthopedic Dog Bed for Large Dogs", phrases) == "dog bed"
    assert upside.phrase_in_title("Stainless Water Bottle", phrases) is None




async def test_virality_is_the_formula_score_of_the_phrase_with_its_inputs_and_weights(market, admin_conn):
    a, org = market["asins"], market["a"]
    idea = await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", a["FAST"])
    await admin_conn.execute(
        "INSERT INTO phrase_virality (phrase, signals, velocity, persistence, source_confirmation, commercial_intent, novelty, volatility_penalty, score, basis) "
        "VALUES ($1, 12, 0.4, 0.5, 0.667, 0.25, 0.6, 0.2, 39.1, '{\"velocity\": \"TikTok hashtag posts +4.0% a week\", \"volatility\": \"Google x\"}')", idea)
    await admin_conn.execute("UPDATE amazon_bestseller_snapshots SET title = $2 WHERE asin = $1", a["CHRT"], f"Deluxe {idea.title()} for big dogs")
    try:
        by = {i.asin: i for i in (await read(org)).items}
        fast, chart = by[a["FAST"]], by[a["CHRT"]]
        assert fast.virality == 39 and fast.score == round((fast.sales_speed + 39) / 2)
        inputs = {m.name: (m.value, m.weight) for m in fast.breakdown if m.part == "virality"}
        assert inputs == {"velocity": (0.4, 0.30), "persistence": (0.5, 0.20), "source_confirmation": (0.667, 0.20),
                          "commercial_intent": (0.25, 0.15), "novelty": (0.6, 0.10), "volatility_penalty": (0.2, -0.15)}
        assert (chart.phrase, chart.social_phrase, chart.virality) == (None, idea, 39)  # its title names the idea
        assert {m.name: m.basis for m in fast.breakdown if m.basis} == {"velocity": "TikTok hashtag posts +4.0% a week", "volatility_penalty": "Google x"}
        assert by[a["SLOW"]].virality == 39  # the same phrase, the same virality: measured on the phrase
        await admin_conn.execute("UPDATE phrase_virality SET signals = 0 WHERE phrase = $1", idea)
        assert next(i for i in (await read(org)).items if i.asin == a["FAST"]).virality is None  # nothing measured: no data, counts as 50
    finally:
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase = $1", idea)


async def test_a_chart_product_naming_none_of_the_clients_phrases_reads_the_phrase_the_ai_gave_it(market, admin_conn):
    a = market["asins"]["CHRT"]
    await admin_conn.execute("INSERT INTO market_product_phrases (asin, phrase, last_seen_on) VALUES ($1, 'velvet hangers', current_date)", a)
    await admin_conn.execute(
        "INSERT INTO phrase_virality (phrase, signals, velocity, persistence, source_confirmation, commercial_intent, novelty, volatility_penalty, score) "
        "VALUES ('velvet hangers', 3, 0.5, 0.2, 0.333, 0.5, 0.4, 0.1, 37.4)")
    try:
        chart = next(i for i in (await read(market["a"])).items if i.asin == a)
        assert (chart.phrase, chart.social_phrase, chart.virality) == (None, "velvet hangers", 37)
    finally:
        await admin_conn.execute("DELETE FROM market_product_phrases WHERE asin = $1", a)
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase = 'velvet hangers'")
