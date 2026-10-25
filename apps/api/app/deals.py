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

Outside the catalogue (phase 2), a deal counts only when demand backs it ("deal-driven demand"):
  market ideas      a deal in the Amazon results for one of the client's market ideas, on a listing whose "bought in the past month" rose
                    since its snapshot before, or is at least HIGH_BOUGHT, or that carries Amazon's best-seller badge
  Best Sellers      a product of a chart in the client's industries that climbed at least CHART_MOVE places or is new on the chart, and is
                    either at least CUT_MIN_PCT cheaper than at the chart's snapshot before or on a deal label in its newest Amazon result

Only comparable offers count: the outlier rule of app/price_position.py drops accessories and bundles priced far from the rest.
`lasting` means the same offer was already discounted at the check before, so it is not a one-off.
"""

from __future__ import annotations

import re

from app.bestsellers import ChartOut, amazon_url
from app.market_ideas import INDUSTRY_IDEAS
from app.price_events import money
from app.price_position import usable_offers
from app.pricing_markets import HOME
from app.upside import CHART_MOVE  # places climbed that count as a move

MARKDOWN_MIN_PCT = 5.0  # a "was" price only a few cents higher is not a deal
CUT_MIN_PCT = 10.0  # a cut between two readings, smaller moves are ordinary price noise
PER_PRODUCT = 5  # deals shown per product, deepest first
HIGH_BOUGHT = 1000  # Amazon's "1K+ bought in past month": enough demand on its own
OUTSIDE_SHOWN = 30

_MONEY = r"(?:\$|₹|rs\.?)\s*"  # amazon.com and amazon.in
_PAY = re.compile(rf"you pay {_MONEY}([\d,]+(?:\.\d+)?)", re.I)
_SAVE_PCT = re.compile(r"save\s+(\d+(?:\.\d+)?)\s*%", re.I)
_SAVE_AMOUNT = re.compile(rf"save\s+{_MONEY}([\d,]+(?:\.\d+)?)", re.I)
_DEAL_WORDS = ("deal", "coupon", "% off", "discount", "sale")
PROMO_KINDS = ("coupon", "save", "prime", "deal")  # promotions that come and go, as opposed to a new list price


def _pct(before: float, after: float) -> float:
    return round(100 * (before - after) / before, 1)


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def _key(offer: dict) -> tuple:
    return (offer.get("listing_id") or offer.get("title"), offer.get("seller"))


def _unique(offers: list[dict]) -> dict[tuple, dict]:
    """{key: offer} for the keys that occur once: two offers from one seller with the same title and no listing id are variants at
    different prices, and matching either across readings would report a price difference between variants as a cut."""
    seen: dict[tuple, list[dict]] = {}
    for offer in offers:
        seen.setdefault(_key(offer), []).append(offer)
    return {key: same[0] for key, same in seen.items() if len(same) == 1}


def google_discounts(previous: list[dict] | None, latest: list[dict]) -> list[dict]:
    """Discounted comparable offers in the newest Google Shopping reading, deepest first, one per listing and seller."""
    _, kept, currency = usable_offers(latest)
    before = _unique(usable_offers(previous or [])[1])
    now = _unique(kept)
    found: dict[tuple, dict] = {}
    for offer in kept:
        price, was = offer["price"], offer.get("was_price")
        prev = before.get(_key(offer)) if _key(offer) in now else None
        if isinstance(was, (int, float)) and was > price and _pct(was, price) >= MARKDOWN_MIN_PCT:
            kind, pct = "marked_down", _pct(was, price)
            lasting = prev is not None and ((prev.get("was_price") or 0) > prev["price"] or prev["price"] <= price)
        elif prev is not None and _pct(prev["price"], price) >= CUT_MIN_PCT:
            kind, pct, was, lasting = "price_cut", _pct(prev["price"], price), prev["price"], False
        else:
            continue
        deal = {"source": "google_shopping", "kind": kind, "seller": offer.get("seller"), "title": offer.get("title"), "url": offer.get("url"), "image_url": offer.get("image_url"),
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
    coupon = "coupon" in text  # "Save 7% with coupon" comes off at checkout; a bare "Save 7%" may already be in the shown price, so it is
    # not taken off again (the archive has no list price to tell): the deal price is never lower than what Amazon shows for sure
    if m := _SAVE_PCT.search(label):
        pct = float(m.group(1))
        return ("save", pct, round(price * (1 - pct / 100), 2) if coupon else price) if 0 < pct < 100 else None
    if m := _SAVE_AMOUNT.search(label):
        amount = _num(m.group(1))
        return ("save", _pct(price, price - amount) if coupon else _pct(price + amount, price), round(price - amount, 2) if coupon else price) \
            if 0 < amount < price else None
    if "prime" in text:
        return "prime", None, None
    if any(word in text for word in _DEAL_WORDS):
        return "deal", None, None
    return None


def amazon_deals(previous: list[dict], latest: list[dict], skip_asins: set[str] = frozenset()) -> list[dict]:
    """Discounted comparable listings in the newest Amazon snapshot of a phrase (rows: asin, title, price, special_offers), deepest first.
    `skip_asins` are the client's own listings."""
    priced = [r for r in latest if r.get("price") and r.get("asin") not in skip_asins]
    _, kept, _ = usable_offers([{**r, "price": float(r["price"]), "currency": HOME.currency} for r in priced])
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
        out.append({"source": "amazon", "asin": row["asin"], "kind": kind, "seller": None, "title": row.get("title"), "url": amazon_url(row["asin"]), "image_url": row.get("image_url"),
                    "price": price, "was_price": was, "deal_price": deal_price, "pct": pct, "label": label, "currency": HOME.currency, "lasting": lasting})
    return sorted(out, key=lambda d: -(d["pct"] or 0))


def _at(deal: dict) -> float:
    return deal["deal_price"] if deal["deal_price"] is not None else deal["price"]


def key_deal(deals: list[dict], own_currency: str | None = None) -> dict:
    """The deal that matters most to the client: the lowest price after the deal, in their own currency when there is one (the deepest
    percentage off may be on a product priced far above theirs)."""
    same = [d for d in deals if not own_currency or d.get("currency") == own_currency]
    return min(same or deals, key=_at)


def action(deals: list[dict], own_price: float | None, own_currency: str | None) -> str:
    """One line on what the client could do about the key deal (key_deal)."""
    same = [d for d in deals if not own_currency or d.get("currency") == own_currency]
    d = key_deal(deals, own_currency)
    at = _at(d)
    if own_price and same and own_price <= at:
        return f"Your price ({money(own_price, d['currency'])}) is at or below every deal here: nothing to change."
    who = f"{d['seller'] or 'An Amazon listing'} at {money(at, d['currency'])}"
    if d["lasting"]:
        return f"{who} was discounted at two checks in a row, so not a one-off. Consider matching it, or keep your price and add value (a bundle, free shipping, your own coupon)."
    if d["kind"] in PROMO_KINDS:
        return f"{who} looks like a short promotion. Hold your price and see whether it is still there at the next check."
    return f"{who} is new since the last check. Wait for the next check before reacting; if your sales slow meanwhile, a short coupon costs less than a permanent cut."


def discount_event(previous: list[dict] | None, latest: list[dict]) -> list[dict]:
    """The competitor_discount price event for one reading: of the discounts that are new (not already there at the reading before), the
    one with the lowest price, the same rule as the advice line (key_deal)."""
    fresh = [d for d in google_discounts(previous, latest) if not d["lasting"]]
    if not fresh:
        return []
    d = key_deal(fresh)
    how = "marked down" if d["kind"] == "marked_down" else "cut"
    return [{
        "kind": "competitor_discount",
        "headline": f"{d['seller'] or 'A seller'} {how} “{d['title']}” {d['pct']:g}%: {money(d['price'], d['currency'])}, was {money(d['was_price'], d['currency'])}.",
        "details": {k: d[k] for k in ("kind", "seller", "title", "price", "was_price", "pct", "currency", "url")},
    }]


def _n(value) -> str:
    return f"{int(value):,}"


def idea_deals(phrase: str, previous: list[dict], latest: list[dict], skip_asins: set[str] = frozenset()) -> list[dict]:
    """Deals with demand behind them in the Amazon results for a market idea (rows also carry bought_past_month and best_seller)."""
    before = {r["asin"]: r for r in previous}
    rows = {r["asin"]: r for r in latest}
    out = []
    for deal in amazon_deals(previous, latest, skip_asins):
        row = rows[deal["asin"]]
        bought, prior = row.get("bought_past_month"), (before.get(deal["asin"]) or {}).get("bought_past_month")
        rising = bool(bought and prior and bought > prior)
        if not (rising or (bought or 0) >= HIGH_BOUGHT or row.get("best_seller")):
            continue
        demand = (f"{_n(bought)}+ bought last month, up from {_n(prior)}" if rising else f"{_n(bought)}+ bought last month" if bought else "Amazon best seller")
        out.append({**deal, "where": f"Amazon results for “{phrase}”", "demand": demand, "rising": rising})
    return out


def idea_industry(name: str, industries: list[str]) -> str | None:
    """The first of the client's industries (in their order) whose market ideas include this one, the category its deals are grouped
    under on the Deals page; None for an idea that is in none of them any more."""
    return next((i for i in industries if any(idea == name for idea, _, _ in INDUSTRY_IDEAS.get(i, []))), None)


def chart_deals(chart: ChartOut, labels: dict[str, list[str]], skip_asins: set[str] = frozenset()) -> list[dict]:
    """Products climbing a Best Sellers chart (or new on it) that are on a deal: cheaper than at the chart's snapshot before, or carrying a
    deal label in their newest Amazon result (`labels`: {asin: labels})."""
    out = []
    for item in chart.items:
        if item.asin in skip_asins or not item.price or not (item.new_on_chart or (item.change or 0) >= CHART_MOVE):
            continue
        deal = None
        if item.previous_price and _pct(item.previous_price, item.price) >= CUT_MIN_PCT:
            deal = {"kind": "price_cut", "pct": _pct(item.previous_price, item.price), "deal_price": item.price, "was_price": item.previous_price, "label": None}
        reads = [(label, read) for label in labels.get(item.asin) or [] if (read := read_label(label, item.price))]
        if reads:
            label, (kind, pct, deal_price) = max(reads, key=lambda r: r[1][1] or 0)
            if deal is None or (pct or 0) > deal["pct"]:
                deal = {"kind": kind, "pct": pct, "deal_price": deal_price, "was_price": None, "label": label}
        if deal is None:
            continue
        demand = f"new on the {chart.label} chart at #{item.rank}" if item.new_on_chart else f"up {item.change} places to #{item.rank} on the {chart.label} chart"
        out.append({"source": "best_sellers", "asin": item.asin, "seller": None, "title": item.title, "url": item.url, "image_url": item.image_url, "price": item.price,
                    "currency": HOME.currency, "lasting": False, **deal, "where": f"{chart.label} Best Sellers", "demand": demand[0].upper() + demand[1:], "rising": True})
    return out


def rank_outside(deals: list[dict]) -> list[dict]:
    """One entry per product, rising demand first, then the deepest deal; at most OUTSIDE_SHOWN."""
    best: dict[str, dict] = {}
    for d in sorted(deals, key=lambda d: (not d["rising"], -(d["pct"] or 0))):
        best.setdefault(d["asin"], d)
    return list(best.values())[:OUTSIDE_SHOWN]
