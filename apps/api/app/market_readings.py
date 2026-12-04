"""A search phrase's daily market reading on each marketplace, from that day's top 20 search results (page 1):

  - demand: Amazon's "bought past month" summed over page 1, kept only when most results show it
  - median price, and the share of results on discount (a deal label on Amazon, a list price above the price elsewhere)
  - churn_7d: the share of page 1 that wasn't on page 1 seven days before (crowding: new sellers and products pushing in)
  - price_change_7d: the median price change of the products on page 1 both days (the page-1 median swings ~25% a day
    with its mix, so only the same products' prices say whether prices are moving)
  - review_gain_per_day: the median reviews (Amazon) or ratings (marketplaces) the same products gained a day over seven days

Seven-day measures need page 1 exactly seven days earlier; without it they are NULL. Amazon comes from
amazon_listing_snapshots (organic results, with "bought past month"); every other marketplace from marketplace_listing_snapshots.
Upserted, so a re-run over days the feed re-read (scrape_feed_lookback_days) replaces them.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import text

TOP_N = 20  # page 1 of a search: what a shopper sees
WEEK = 7

UPSERT = text(f"""
with page as (
    select 'amazon' as marketplace, phrase, captured_on as day, asin as item, price,
           bought_past_month as bought, cardinality(special_offers) > 0 as discounted, reviews
    from amazon_listing_snapshots
    where coalesce(organic_rank, rank) <= {TOP_N} and price is not null and captured_on >= cast(:since as date) - {WEEK}
    union all
    select marketplace, query, captured_on, product_id, price,
           null, case when mrp is null then null else mrp > price end, rating_count
    from marketplace_listing_snapshots
    where page_type = 'search' and rank <= {TOP_N} and marketplace <> 'amazon' and country = :country
      and captured_on >= cast(:since as date) - {WEEK}
),
pages as (select distinct marketplace, phrase, day from page),
today as (
    select marketplace, phrase, day, count(*) as listings,
           case when count(bought) * 2 >= count(*) then sum(bought) end as demand,
           percentile_cont(0.5) within group (order by price) as median_price,
           avg(case when discounted is null then null when discounted then 1.0 else 0.0 end) as discount_share
    from page where day >= :since
    group by marketplace, phrase, day
),
week as (
    select now_.marketplace, now_.phrase, now_.day,
           avg(case when before.item is null then 1.0 else 0.0 end) as churn_7d,
           percentile_cont(0.5) within group (order by now_.price / before.price - 1) filter (where before.price > 0) as price_change_7d,
           percentile_cont(0.5) within group (order by (now_.reviews - before.reviews)::float / {WEEK})
               filter (where now_.reviews >= before.reviews) as review_gain_per_day
    from page now_
    join pages earlier on earlier.marketplace = now_.marketplace and earlier.phrase = now_.phrase and earlier.day = now_.day - {WEEK}
    left join page before on before.marketplace = now_.marketplace and before.phrase = now_.phrase and before.day = earlier.day
     and before.item = now_.item
    where now_.day >= :since
    group by now_.marketplace, now_.phrase, now_.day
)
insert into phrase_market_readings (marketplace, phrase, captured_on, listings, demand, median_price, discount_share,
                                    churn_7d, price_change_7d, review_gain_per_day, computed_at)
select t.marketplace, left(t.phrase, 200), t.day, t.listings, t.demand, t.median_price, t.discount_share,
       w.churn_7d, w.price_change_7d, w.review_gain_per_day, now()
from today t left join week w using (marketplace, phrase, day)
on conflict (marketplace, phrase, captured_on) do update set
    listings = excluded.listings, demand = excluded.demand, median_price = excluded.median_price,
    discount_share = excluded.discount_share, churn_7d = excluded.churn_7d, price_change_7d = excluded.price_change_7d,
    review_gain_per_day = excluded.review_gain_per_day, computed_at = excluded.computed_at
""")


async def upsert_readings(db, since: date, country: str) -> int:
    """Work out and store every phrase's reading on every marketplace for the days from `since`. Returns rows written."""
    if country not in ("US", "IN"):
        raise ValueError(f"unknown market {country!r}: expected US or IN")
    result = await db.execute(UPSERT, {"since": since, "country": country})
    return result.rowcount
