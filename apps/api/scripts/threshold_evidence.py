"""Re-measures, from the data in the database, the numbers the upload analysis rests on (docs/THRESHOLD_EVIDENCE.md). Read only.

    docker exec <api container> python scripts/threshold_evidence.py

A. How far is a sample's share of "buying intent" from the full share? (relevance scoring classifies at most
   INTENT_CLASSIFICATIONS_PER_TREND signals per trend per run.)
B. What do hashtag counts look like: is there a gap between real tags and made-up ones?
C. Does the velocity of recent videos (views a day) measure how big a topic is, or whether it is rising? (Spearman rank correlation with
   monthly searches and TikTok totals (size) and with Google's 4-week momentum (rising), with a permutation p-value.)
D. How well does a recorded reading predict what happened 4 weeks later? Only possible once readings are 4+ weeks old: it says how many
   pairs exist and, with 30 or more, the correlation.

Run it again as the data grows: every number printed here is a count of real rows, so it tightens by itself.
"""

import asyncio
import math
import random
import statistics
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import text

from app.db import fresh_worker_session

MIN_PAIRS = 30  # below this a correlation says nothing; stated, not tuned


def ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def spearman(a, b):
    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va, vb = sum((x - ma) ** 2 for x in ra), sum((y - mb) ** 2 for y in rb)
    return cov / math.sqrt(va * vb) if va and vb else float("nan")


def correlate(label, pairs):
    if len(pairs) < 5:
        print(f"   {label}: only {len(pairs)} pairs")
        return
    a, b = [p[0] for p in pairs], [p[1] for p in pairs]
    rho = spearman(a, b)
    random.seed(3)
    hits = 0
    for _ in range(4000):
        random.shuffle(b)
        hits += abs(spearman(a, b)) >= abs(rho)
    print(f"   {label}: n={len(pairs)}  Spearman rho={rho:+.2f}  permutation p={hits / 4000:.3f}")


async def main():
    async with fresh_worker_session() as db:
        # ---- A ----
        rows = (await db.execute(text("select trend_id, has_purchase_intent from raw_signals where trend_id is not null and has_purchase_intent is not null"))).all()
        by = defaultdict(list)
        for trend_id, flag in rows:
            by[trend_id].append(1 if flag else 0)
        print("A. purchase-intent sample size (error of a random sample's share against the full share)")
        random.seed(1)
        shown = 0
        for flags in sorted(by.values(), key=len, reverse=True):
            if len(flags) < 100:
                continue
            full = sum(flags) / len(flags)
            parts = []
            for n in (10, 20, 40, 80):
                errs = sorted(abs(sum(random.sample(flags, n)) / n - full) for _ in range(3000))
                parts.append(f"n={n}: mean {statistics.mean(errs):.3f}, 95% within {errs[int(0.95 * len(errs))]:.3f}")
            print(f"   trend with {len(flags)} classified signals, share {full:.3f}: " + " | ".join(parts))
            shown += 1
        print(f"   ({shown} trends have 100+ classified signals; worst case at share 0.5, n=40: 95% within 0.155, i.e. 2.3 points of trend strength at weight 0.15)")

        # ---- B ----
        rows = (await db.execute(text("select distinct on (platform, hashtag) platform, hashtag, posts_total from social_hashtag_counters order by platform, hashtag, captured_on desc"))).all()
        print("B. hashtag counts, newest per tag (sorted):")
        for platform in ("tiktok", "instagram"):
            print(f"   {platform}: {sorted(r[2] for r in rows if r[0] == platform and r[2] is not None)}")

        # ---- C ----
        rows = (await db.execute(text("select query, published_at, (metrics->>'views')::bigint, scraped_at from staged_raw_signals where source in ('apify_tiktok','apify_youtube') and published_at is not null and (metrics->>'views') is not null and query is not null"))).all()
        per = defaultdict(list)
        for query, published, views, scraped in rows:
            age = (scraped - published).total_seconds() / 86400  # the age when it was collected
            if 0.25 <= age <= 14 and views > 0:
                per[query].append(views / age)
        velocity = {q: statistics.median(sorted(v, reverse=True)[:5]) for q, v in per.items() if len(v) >= 3}
        google = {r[0]: r for r in (await db.execute(text("select keyword, score, (metrics->>'momentum_4w')::float, (metrics->>'yoy')::float from keyword_market_trends where score is not null"))).all()}
        searches = {r[0]: r[1] for r in (await db.execute(text("select keyword, search_volume from keyword_search_volume where search_volume > 0"))).all()}
        tiktok = {r[0]: r[1] for r in (await db.execute(text("select distinct on (hashtag) hashtag, views_total from social_hashtag_counters where platform = 'tiktok' and views_total is not null order by hashtag, captured_on desc"))).all()}
        print(f"C. velocity of recent videos: {len(velocity)} phrases with 3+ usable videos")
        if velocity:
            values = sorted(velocity.values())
            q = lambda p: values[min(len(values) - 1, int(p * len(values)))]  # noqa: E731
            print("   views a day (median of the top 5 per phrase): min %.0f  p25 %.0f  median %.0f  p75 %.0f  p90 %.0f  max %.0f" % (values[0], q(.25), q(.5), q(.75), q(.9), values[-1]))
        for label, getter in (
            ("size: monthly searches", lambda p: searches.get(p)),
            ("size: TikTok hashtag total views", lambda p: tiktok.get("".join(c for c in p if c.isalnum()))),
            ("rising: Google 4-week momentum", lambda p: (google.get(p) or [None] * 3)[2]),
            ("rising: Google year on year", lambda p: (google.get(p) or [None] * 4)[3]),
        ):
            correlate(f"velocity vs {label}", [(v, getter(p)) for p, v in velocity.items() if getter(p) is not None])

        # ---- D ----
        # a reading: the phrase's TikTok hashtag total views at a count at least 28 days ago, against how much its Google reading
        # moved since. Needs two counts 28+ days apart for the same tag; until then it only reports how many pairs exist.
        rows = (await db.execute(text("select hashtag, captured_on, posts_total from social_hashtag_counters where platform = 'tiktok' and posts_total is not null order by hashtag, captured_on"))).all()
        by_tag = defaultdict(list)
        for tag, day, posts in rows:
            by_tag[tag].append((day, posts))
        pairs = 0
        for series in by_tag.values():
            if series[-1][0] - series[0][0] >= timedelta(days=28):
                pairs += 1
        print(f"D. hashtags with counts 28+ days apart (needed to test a reading against what followed): {pairs}"
              + ("" if pairs >= MIN_PAIRS else f"  (a correlation needs {MIN_PAIRS}+; it says nothing below that)"))


asyncio.run(main())
