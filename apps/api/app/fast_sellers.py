"""Which Amazon listings under a phrase are selling fast for how long they have been collecting reviews.

Amazon's own "bought in the past month" is rounded, and a listing with many sales and few reviews is usually a newer one selling quickly,
but reviews lag and some sellers push them: this is a lead to check, not proof of a launch (docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md).
No cutoff taken from thin air: a listing counts only if it sells at least as much as the MEDIAN listing of the same search, and the
listings are ranked by sales per review. With too few listings to know what a typical one sells, nothing is picked.
"""

from __future__ import annotations

import statistics

MIN_LISTINGS = 10  # listings with a sales figure and reviews, below which "the typical listing" means little
PER_PHRASE = 3


def pick_fast_sellers(listings: list[dict], previous_bought: dict[str, int | None] | None = None) -> list[dict]:
    """listings: [{asin, title, price, reviews, bought}] from one snapshot of one search. previous_bought: {asin: bought} from the snapshot
    at least a few days earlier, if there is one. Returns up to PER_PHRASE listings, best sales per review first, each with `bought_before`."""
    known = {l["asin"]: l for l in listings if l.get("bought") and l.get("reviews")}
    if len(known) < MIN_LISTINGS:
        return []
    typical = statistics.median(l["bought"] for l in known.values())
    chosen = sorted((l for l in known.values() if l["bought"] >= typical), key=lambda l: (-l["bought"] / l["reviews"], -l["bought"], l["asin"]))
    return [{**l, "bought_before": (previous_bought or {}).get(l["asin"])} for l in chosen[:PER_PHRASE]]
