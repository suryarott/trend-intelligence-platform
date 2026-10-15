"""Competitor discounts for the Deals page (phase 1): which competitor offers for a client's products are on a deal, and what the client
could do about it. Pure functions, no database, no network; the reading is app/routers/deals.py and the alert app/tasks/price_events.py.

Two sources, both already collected (no extra paid call):
  Google Shopping   the weekly price readings of the products a client follows (merchant_search_prices.offers):
                    marked_down  the offer shows a "was" price at least MARKDOWN_MIN_PCT above its price
                    price_cut    the same listing from the same seller is at least CUT_MIN_PCT cheaper than in the reading before
  Amazon            the search results for each catalogue product's search phrase, about weekly (amazon_listing_snapshots):
                    coupon       "You pay $X with coupon"
                    save         "Save 7%", "Save $5"
                    prime        "Exclusive Prime price" (no amount shown)
                    deal         any other deal wording ("Limited time deal")
                    price_cut    the same ASIN at least CUT_MIN_PCT cheaper than at its snapshot before

Only comparable offers count: the outlier rule of app/price_position.py drops accessories and bundles priced far from the rest.
`lasting` means the same offer was already discounted at the check before, so it is not a one-off.
"""

from __future__ import annotations

import re

from app.price_events import money
from app.price_position import usable_offers

MARKDOWN_MIN_PCT = 5.0  # a "was" price only a few cents higher is not a deal
CUT_MIN_PCT = 10.0  # a cut between two readings, smaller moves are ordinary price noise
PER_PRODUCT = 5  # deals shown per product, deepest first

_PAY = re.compile(r"you pay \$\s*([\d,]+(?:\.\d+)?)", re.I)
_SAVE_PCT = re.compile(r"save\s+(\d+(?:\.\d+)?)\s*%", re.I)
_SAVE_AMOUNT = re.compile(r"save\s+\$\s*([\d,]+(?:\.\d+)?)", re.I)
_DEAL_WORDS = ("deal", "coupon", "% off", "discount", "sale")
PROMO_KINDS = ("coupon", "save", "prime", "deal")  # promotions that come and go, as opposed to a new list price


def _pct(before: float, after: float) -> float:
    return round(100 * (before - after) / before, 1)


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def _key(offer: dict) -> tuple:
    return (offer.get("listing_id") or offer.get("title"), offer.get("seller"))


def google_discounts(previous: list[dict] | None, latest: list[dict]) -> list[dict]:
    """Discounted comparable offers in the newest Google Shopping reading, deepest first, one per listing and seller."""
    _, kept, currency = usable_offers(latest)
    before: dict[tuple, dict] = {}
    for offer in usable_offers(previous or [])[1]:
        before.setdefault(_key(offer), offer)
    found: dict[tuple, dict] = {}
    for offer in kept:
        price, was, prev = offer["price"], offer.get("was_price"), before.get(_key(offer))
        if isinstance(was, (int, float)) and was > price and _pct(was, price) >= MARKDOWN_MIN_PCT:
            kind, pct = "marked_down", _pct(was, price)
            lasting = prev is not None and ((prev.get("was_price") or 0) > prev["price"] or prev["price"] <= price)
        elif prev is not None and _pct(prev["price"], price) >= CUT_MIN_PCT:
            kind, pct, was, lasting = "price_cut", _pct(prev["price"], price), prev["price"], False
        else:
            continue
        deal = {"source": "google_shopping", "kind": kind, "seller": offer.get("seller"), "title": offer.get("title"), "url": offer.get("url"),
                "price": price, "was_price": float(was), "deal_price": price, "pct": pct, "label": None, "currency": currency, "lasting": lasting}
        if _key(offer) not in found or pct > found[_key(offer)]["pct"]:
            found[_key(offer)] = deal
    return sorted(found.values(), key=lambda d: -d["pct"])


def read_label(label: str, price: float) -> tuple[str, float | None, float | None] | None:
    """(kind, percent off, price after the deal) for one Amazon deal label, None when the label is not a deal."""
    text = label.lower()
    if m := _PAY.search(label):
        pay = _num(m.group(1))
        return ("coupon", _pct(price, pay), pay) if 0 < pay < price else None
    if m := _SAVE_PCT.search(label):
        pct = float(m.group(1))
        return ("save", pct, round(price * (1 - pct / 100), 2)) if 0 < pct < 100 else None
    if m := _SAVE_AMOUNT.search(label):
        amount = _num(m.group(1))
        return ("save", _pct(price, price - amount), round(price - amount, 2)) if 0 < amount < price else None
    if "prime" in text:
        return "prime", None, None
    if any(word in text for word in _DEAL_WORDS):
        return "deal", None, None
    return None


def amazon_deals(previous: list[dict], latest: list[dict], skip_asins: set[str] = frozenset()) -> list[dict]:
    """Discounted comparable listings in the newest Amazon snapshot of a phrase (rows: asin, title, price, special_offers), deepest first.
    `skip_asins` are the client's own listings."""
    priced = [r for r in latest if r.get("price") and r.get("asin") not in skip_asins]
    _, kept, _ = usable_offers([{**r, "price": float(r["price"]), "currency": "USD"} for r in priced])
    before = {r["asin"]: r for r in previous}
    out: list[dict] = []
    for row in kept:
        price, prev = row["price"], before.get(row["asin"])
        pairs = [(label, read) for label in row.get("special_offers") or [] if (read := read_label(label, price))]
        if pairs:
            label, (kind, pct, deal_price) = max(pairs, key=lambda p: p[1][1] or 0)  # the deepest of its labels
            was, lasting = None, bool(prev and any(read_label(x, price) for x in prev.get("special_offers") or []))
        elif prev and prev.get("price") and _pct(float(prev["price"]), price) >= CUT_MIN_PCT:
            kind, pct, deal_price, label, was, lasting = "price_cut", _pct(float(prev["price"]), price), price, None, float(prev["price"]), False
        else:
            continue
        out.append({"source": "amazon", "kind": kind, "seller": None, "title": row.get("title"), "url": f"https://www.amazon.com/dp/{row['asin']}",
                    "price": price, "was_price": was, "deal_price": deal_price, "pct": pct, "label": label, "currency": "USD", "lasting": lasting})
    return sorted(out, key=lambda d: -(d["pct"] or 0))


def action(deals: list[dict], own_price: float | None, own_currency: str | None) -> str:
    """One line on what the client could do, about the deal that matters most to them: the lowest price after the deal (the deepest
    percentage off may be on a product priced far above theirs)."""
    same = [d for d in deals if not own_currency or d.get("currency") == own_currency]
    d = min(same or deals, key=lambda d: d["deal_price"] if d["deal_price"] is not None else d["price"])
    at = d["deal_price"] if d["deal_price"] is not None else d["price"]
    if own_price and same and own_price <= at:
        return f"Your price ({money(own_price, d['currency'])}) is at or below every deal here: nothing to change."
    who = f"{d['seller'] or 'An Amazon listing'} at {money(at, d['currency'])}"
    if d["lasting"]:
        return f"{who} was discounted at two checks in a row, so not a one-off. Consider matching it, or keep your price and add value (a bundle, free shipping, your own coupon)."
    if d["kind"] in PROMO_KINDS:
        return f"{who} looks like a short promotion. Hold your price and see whether it is still there at the next check."
    return f"{who} is new since the last check. Wait for the next check before reacting; if your sales slow meanwhile, a short coupon costs less than a permanent cut."


def discount_event(previous: list[dict] | None, latest: list[dict]) -> list[dict]:
    """The competitor_discount price event for one reading: the deepest discount that is new (not already there at the reading before)."""
    fresh = [d for d in google_discounts(previous, latest) if not d["lasting"]]
    if not fresh:
        return []
    d = fresh[0]
    how = "marked down" if d["kind"] == "marked_down" else "cut"
    return [{
        "kind": "competitor_discount",
        "headline": f"{d['seller'] or 'A seller'} {how} “{d['title']}” {d['pct']:g}%: {money(d['price'], d['currency'])}, was {money(d['was_price'], d['currency'])}.",
        "details": {k: d[k] for k in ("kind", "seller", "title", "price", "was_price", "pct", "currency", "url")},
    }]
