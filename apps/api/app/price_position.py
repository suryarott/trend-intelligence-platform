"""Where a client's price sits among the market's offers (competitor pricing).

Pure functions on the offers of one Google Shopping search (parse_search_offers in
app/connectors/dataforseo_merchant.py): no database, no network. Designed from the phase 0
data check (docs/COMPETITOR_PRICING_PHASE0.md, real responses in tests/fixtures/):

- A search returns ~50 priced offers with seller names, all of the right kind of product but of
  mixed tiers (the 75th percentile is typically 2.3 to 3 times the 25th). So the answer is a
  PERCENTILE and a PRICE BAND, not only a gap to the median.
- Offers are NOT excluded by how closely their title matches the client's product: real
  comparables have brand-led titles ("Gray Nicolls Indoor 100 Bat"). Titles only rank the
  "closest matches".
- Only prices below 25% or above 400% of the median are dropped as outliers (the first draft,
  40% to 250%, deleted genuine premium products).
- The position label is relative to that band, not to the median +/- 10%: with a band this wide a
  +/-10% rule would call nearly every product "below" or "above". Under the 25th percentile = low
  end, over the 75th = high end, between = typical range. The price index (price / median) is
  still shown as a number.
- Nothing is converted between currencies; a mismatch is reported, not guessed.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import datetime

# Rule parameters, kept together so they can move into a versioned rule later.
OUTLIER_LOW, OUTLIER_HIGH = 0.25, 4.0  # kept: 25%..400% of the median
MIN_OFFERS = 3  # fewer offers than this is "not enough to compare"
HIGH_OFFERS, HIGH_SELLERS = 20, 8
MEDIUM_OFFERS, MEDIUM_SELLERS = 8, 3
CLOSEST_MATCHES = 5
_STOPWORDS = {"the", "and", "for", "with", "from", "pack", "new", "set"}


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Linear-interpolated percentile of an ascending list (fraction 0..1)."""
    position = fraction * (len(sorted_values) - 1)
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"\w+", (text or "").casefold()) if (len(t) >= 3 or t.isdigit()) and t not in _STOPWORDS}


def closest_matches(title: str, offers: list[dict], k: int = CLOSEST_MATCHES) -> list[dict]:
    """The offers whose titles share the most words with the client's product name, best
    first, each with `match` = the share of the product's words found (0..1). Offers sharing
    nothing are not shown. Word overlap rather than an embedding model: it is what tells
    "Kashmir Willow" from "English Willow", works in German, and is cheap enough to run on
    every page view."""
    wanted = _tokens(title)
    if not wanted:
        return []
    scored = []
    for offer in offers:
        share = len(wanted & _tokens(offer.get("title", ""))) / len(wanted)
        if share > 0:
            scored.append({**offer, "match": round(share, 2)})
    scored.sort(key=lambda o: -o["match"])
    return scored[:k]


def confidence(offers_used: int, sellers: int) -> str:
    if offers_used >= HIGH_OFFERS and sellers >= HIGH_SELLERS:
        return "high"
    if offers_used >= MEDIUM_OFFERS and sellers >= MEDIUM_SELLERS:
        return "medium"
    return "low"


def usable_offers(offers: list[dict]) -> tuple[list[dict], list[dict], str | None]:
    """(offers in the market's currency, those left after the outlier rule, the currency).
    The market's currency is the most common one among the offers."""
    currencies = Counter(o["currency"] for o in offers if o.get("currency"))
    currency = currencies.most_common(1)[0][0] if currencies else None
    # A price of zero or below is a parsing slip, not an offer: a band of only negative prices kept nothing and crashed summarize().
    same = [o for o in offers if o.get("currency") == currency and (o.get("price") or 0) > 0] if currency else []
    if not same:
        return [], [], currency
    median_all = statistics.median(o["price"] for o in same)
    return same, [o for o in same if OUTLIER_LOW * median_all <= o["price"] <= OUTLIER_HIGH * median_all], currency


def summarize(offers: list[dict], own_price: float | None = None, own_currency: str | None = None) -> dict:
    """The market band for one reading and, when the client's price is known, where it sits.

    Returns {"state": "insufficient", ...} below MIN_OFFERS, else {"state": "ready", "market":
    {...}, "own": {...} | None, "own_note": "no_price" | "currency_mismatch" | None}."""
    same, kept, currency = usable_offers(offers)
    base = {"offers_total": len(offers), "currency": currency}
    if len(same) < MIN_OFFERS or not kept:
        return {"state": "insufficient", **base}

    prices = sorted(o["price"] for o in kept)
    sellers = len({o["seller"] for o in kept if o.get("seller")})
    cheapest = min(kept, key=lambda o: o["price"])
    market = {
        **base,
        "offers_used": len(kept),
        "excluded_outliers": len(same) - len(kept),
        "other_currency": len(offers) - len(same),
        "sellers": sellers,
        "min": prices[0], "p25": percentile(prices, 0.25), "median": statistics.median(prices),
        "p75": percentile(prices, 0.75), "max": prices[-1],
        "cheapest_seller": cheapest.get("seller"),
        "confidence": confidence(len(kept), sellers),
    }

    own, note = None, None
    if own_price is None or own_price <= 0:
        note = "no_price"
    elif own_currency and own_currency != currency:
        note = "currency_mismatch"
    else:
        index = own_price / market["median"]
        own = {
            "price": float(own_price),
            "index": round(index, 3),
            "cheaper_than_pct": round(100 * sum(1 for p in prices if p > own_price) / len(prices)),
            "position": "low" if own_price < market["p25"] else "high" if own_price > market["p75"] else "typical",
            "gap_to_cheapest": round(own_price - market["min"], 2),
        }
    return {"state": "ready", "market": market, "own": own, "own_note": note}


def median_change(history: list[tuple[datetime, float]], days: int) -> dict | None:
    """Change of the market median over the last `days`, from readings sorted oldest first:
    {"pct": +/-%, "since": the earlier reading's date}. None while there is no earlier reading
    inside the window ("not enough history yet")."""
    if len(history) < 2:
        return None
    latest_at, latest = history[-1]
    window = [(at, med) for at, med in history[:-1] if (latest_at - at).days <= days and med]
    if not window:
        return None
    at, med = window[0]
    return {"pct": round(100 * (latest / med - 1), 1), "since": at.date().isoformat()}
