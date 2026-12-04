"""Measures, from the marketplace data already in the database, how per-phrase market readings move, so the market stage
cut-offs (Demand rising / Steady / Crowding / Fading) rest on real numbers (docs/MARKET_STAGE_EVIDENCE.md). Read only.

    docker exec <api container> python scripts/market_stage_evidence.py

Run it in each market's API container: US and India have separate databases (amazon_listing_snapshots is amazon.com in
the US database and amazon.in in the India one; marketplace_listing_snapshots holds Flipkart and other marketplaces).

A. Coverage: phrases, days and date range per source.
B. Per phrase and day, over the top TOP_N search results: demand (sum of Amazon "bought past month"), distinct brands
   (marketplaces only: Amazon rows carry no brand), median price, share of listings on discount. For each, the
   distribution (p10..p90) of the 7-day and 28-day relative change across phrases.
C. Reviews (Amazon) / rating counts (marketplaces) gained per day by the same product seen 6-8 days apart.
D. Noise floor: the same changes between consecutive days, which a real 7-day move has to beat.
E. The 7-day changes grouped by the lifecycle stage of the trends the phrase's products map to (does the attention
   stage already agree with the market?).
F. Measures that don't move with page 1's mix (the first run showed the page-1 median price swings ~25% a day): the
   same product's price change, and churn (the share of today's top TOP_N that wasn't there before: crowding, where
   search rows carry no brand). Over 7 days, against the same over 1 day as the noise floor.
"""

import asyncio
import statistics
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings

TOP_N = 20  # page 1 of a search: what a shopper sees
MIN_PHRASES = 10  # below this a distribution says nothing; stated, not tuned
QUANTILES = (10, 25, 50, 75, 90)

AMAZON_DAILY = f"""
select 'amazon' as source, phrase, captured_on,
       count(*) as listings,
       sum(bought_past_month) as demand,
       count(bought_past_month) as demand_rows,
       null::bigint as brands,
       percentile_cont(0.5) within group (order by price) as median_price,
       avg(case when cardinality(special_offers) > 0 then 1.0 else 0.0 end) as discount_share
from amazon_listing_snapshots
where coalesce(organic_rank, rank) <= {TOP_N}
group by phrase, captured_on
"""

MARKETPLACE_DAILY = f"""
select marketplace || ':' || country as source, query as phrase, captured_on,
       count(*) as listings,
       null::bigint as demand,
       0 as demand_rows,
       count(distinct lower(brand)) as brands,
       percentile_cont(0.5) within group (order by price) as median_price,
       avg(case when mrp > price then 1.0 else 0.0 end) as discount_share
from marketplace_listing_snapshots
where page_type = 'search' and rank <= {TOP_N}
group by marketplace, country, query, captured_on
"""

# The same product, same phrase, seen 6-8 days apart: what it gained per day. Amazon reviews and marketplace rating
# counts both only grow, so a negative gain is a different listing variant and is left out.
AMAZON_GAIN = f"""
select 'amazon', a.phrase, (b.reviews - a.reviews)::float / (b.captured_on - a.captured_on)
from amazon_listing_snapshots a
join amazon_listing_snapshots b on b.phrase = a.phrase and b.asin = a.asin
 and b.captured_on - a.captured_on between 6 and 8
where coalesce(a.organic_rank, a.rank) <= {TOP_N} and a.reviews is not null and b.reviews >= a.reviews
"""

MARKETPLACE_GAIN = f"""
select a.marketplace || ':' || a.country, a.query, (b.rating_count - a.rating_count)::float / (b.captured_on - a.captured_on)
from marketplace_listing_snapshots a
join marketplace_listing_snapshots b on b.marketplace = a.marketplace and b.country = a.country and b.query = a.query
 and b.product_id = a.product_id and b.page_type = a.page_type and b.captured_on - a.captured_on between 6 and 8
where a.page_type = 'search' and a.rank <= {TOP_N} and a.rating_count is not null and b.rating_count >= a.rating_count
"""

# The phrase each mapped product is searched as (app/search_phrase.py phrase_of), with the trend's attention stage.
PHRASE_STAGES = """
select distinct coalesce(lower(p.attributes->'search_query'->>0), lower(p.name)) as phrase, t.lifecycle_stage
from trend_product_mapping m
join products p on p.id = m.product_id
join trends t on t.id = m.trend_id
where t.lifecycle_stage is not null
"""

# Page 1 on `lag` days earlier against page 1 now, per phrase and day: churn and the same products' median price change.
PAGE_PAIRS = f"""
with page as (
    select 'amazon' as source, phrase, captured_on as day, asin as item, price
    from amazon_listing_snapshots where coalesce(organic_rank, rank) <= {TOP_N}
    union all
    select marketplace || ':' || country, query, captured_on, product_id, price
    from marketplace_listing_snapshots where page_type = 'search' and rank <= {TOP_N}
),
days as (select distinct source, phrase, day from page)
select now_.source, now_.phrase, now_.day,
       avg(case when before.item is null then 1.0 else 0.0 end) as churn,
       percentile_cont(0.5) within group (order by now_.price / before.price - 1)
           filter (where before.price > 0) as same_product_price
from page now_
join days d on d.source = now_.source and d.phrase = now_.phrase and d.day = now_.day - cast(:lag as integer)
left join page before on before.source = now_.source and before.phrase = now_.phrase and before.day = d.day
 and before.item = now_.item
group by now_.source, now_.phrase, now_.day
"""

MEASURES = ("demand", "brands", "median_price", "discount_share")


def quantiles(values):
    """p10..p90 of a list, or None when too few values to mean anything."""
    if len(values) < MIN_PHRASES:
        return None
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return [cuts[q - 1] for q in QUANTILES]


def show(label, values, unit=""):
    q = quantiles(values)
    if q is None:
        print(f"   {label}: only {len(values)} values")
        return
    body = "  ".join(f"p{p}={v:+.3f}{unit}" if unit == "" else f"p{p}={v:.2f}{unit}" for p, v in zip(QUANTILES, q))
    print(f"   {label}: n={len(values)}  {body}")


def relative_change(now, then):
    """(now - then) / then; None when either side is missing or the base is zero."""
    if now is None or then is None or float(then) == 0:
        return None
    return (float(now) - float(then)) / float(then)


def changes(series, lag_days, tolerance):
    """For each phrase, the change of each measure from its reading lag_days (+-tolerance) before its latest reading.
    Latest-only keeps one value per phrase, so a phrase with many days doesn't outweigh the rest."""
    out = {m: [] for m in MEASURES}
    for days in series.values():
        latest = max(days)
        then = next((latest - timedelta(days=lag_days + d) for d in sorted(range(-tolerance, tolerance + 1), key=abs)
                     if latest - timedelta(days=lag_days + d) in days), None)
        if then is None:
            continue
        for m in MEASURES:
            c = relative_change(days[latest][m], days[then][m])
            if c is not None:
                out[m].append(c)
    return out


def daily_changes(series):
    """Every consecutive-day change of each measure, all phrases pooled: the day-to-day noise."""
    out = {m: [] for m in MEASURES}
    for days in series.values():
        for d, row in days.items():
            prev = days.get(d - timedelta(days=1))
            if prev is None:
                continue
            for m in MEASURES:
                c = relative_change(row[m], prev[m])
                if c is not None:
                    out[m].append(c)
    return out


async def main():
    # The cross-tenant role: products and trend_product_mapping are row-level secured per organization.
    engine = create_async_engine(settings.database_url_platform_admin, poolclass=NullPool)
    async with async_sessionmaker(engine)() as db:
        rows = (await db.execute(text(AMAZON_DAILY))).mappings().all()
        rows += (await db.execute(text(MARKETPLACE_DAILY))).mappings().all()
        gains = (await db.execute(text(AMAZON_GAIN))).all() + (await db.execute(text(MARKETPLACE_GAIN))).all()
        stages = (await db.execute(text(PHRASE_STAGES))).all()
        pairs = {lag: (await db.execute(text(PAGE_PAIRS), {"lag": lag})).all() for lag in (1, 7)}
    await engine.dispose()

    # source -> phrase -> day -> measures; demand only where most of page 1 shows a "bought past month" figure
    by_source = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        demand = r["demand"] if r["demand_rows"] * 2 >= r["listings"] else None
        by_source[r["source"]][r["phrase"]][r["captured_on"]] = {
            "demand": demand, "brands": r["brands"], "median_price": r["median_price"], "discount_share": r["discount_share"]}

    print("A. coverage (search pages, top", TOP_N, "results)")
    if not by_source:
        print("   no snapshot rows at all")
    for source, series in sorted(by_source.items()):
        all_days = [d for days in series.values() for d in days]
        span = [len(days) for days in series.values()]
        print(f"   {source}: {len(series)} phrases, {len(set(all_days))} distinct days {min(all_days)}..{max(all_days)}, "
              f"days per phrase median {statistics.median(span):.0f} max {max(span)}, "
              f"phrases with 8+ days {sum(s >= 8 for s in span)}, with 29+ days {sum(s >= 29 for s in span)}")

    for source, series in sorted(by_source.items()):
        print(f"\nB. {source}: relative change per phrase (latest reading vs 7 and 28 days before)")
        for lag, tol in ((7, 1), (28, 3)):
            ch = changes(series, lag, tol)
            for m in MEASURES:
                if m != ("brands" if source == "amazon" else "demand"):  # Amazon has no brand, marketplaces no demand
                    show(f"{lag:>2}d {m}", ch[m])
        print(f"D. {source}: day-to-day change (noise floor)")
        noise = daily_changes(series)
        for m in MEASURES:
            if noise[m]:
                show(f"1d {m}", noise[m])

    print("\nC. reviews / rating counts gained per day by the same product 6-8 days apart (per-phrase median)")
    per_phrase = defaultdict(list)
    for source, phrase, gain in gains:
        per_phrase[(source, phrase)].append(gain)
    by_src = defaultdict(list)
    for (source, _), g in per_phrase.items():
        by_src[source].append(statistics.median(g))
    if not by_src:
        print("   no product seen twice 6-8 days apart yet")
    for source, values in sorted(by_src.items()):
        show(source, values, unit="/day")

    print("\nF. churn and same-product price change (7 days: latest per phrase; 1 day: every pair, the noise floor)")
    for lag in (7, 1):
        if lag == 7:  # one value per phrase, its newest pair, so a phrase with many days doesn't outweigh the rest
            newest = {}
            for source, phrase, day, churn, price in pairs[lag]:
                if (source, phrase) not in newest or day > newest[(source, phrase)][0]:
                    newest[(source, phrase)] = (day, churn, price)
            values = [(source, churn, price) for (source, _), (_, churn, price) in newest.items()]
        else:
            values = [(source, churn, price) for source, _, _, churn, price in pairs[lag]]
        by_src = defaultdict(lambda: {"churn": [], "price": []})
        for source, churn, price in values:
            by_src[source]["churn"].append(float(churn))
            if price is not None:
                by_src[source]["price"].append(float(price))
        if not by_src:
            print(f"   {lag}d: no pairs yet")
        for source, v in sorted(by_src.items()):
            show(f"{source} {lag}d churn", v["churn"])
            show(f"{source} {lag}d same-product price", v["price"])

    print("\nE. 7-day change by the attention stage of trends mapped to the phrase")
    stage_of = defaultdict(set)
    for phrase, stage in stages:
        stage_of[phrase].add(stage)
    print(f"   {len(stage_of)} phrases have a mapped trend with a stage")
    for source, series in sorted(by_source.items()):
        grouped = defaultdict(lambda: defaultdict(dict))
        for phrase, days in series.items():
            for stage in stage_of.get(phrase, ()):
                grouped[stage][phrase] = days
        for stage, sub in sorted(grouped.items()):
            ch = changes(sub, 7, 1)
            medians = {m: statistics.median(v) for m, v in ch.items() if v}
            body = "  ".join(f"{m}={v:+.3f}" for m, v in medians.items())
            print(f"   {source} {stage}: {len(sub)} phrases  median {body or 'no 7-day pairs yet'}")


if __name__ == "__main__":
    asyncio.run(main())
