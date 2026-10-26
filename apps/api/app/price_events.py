"""What changed in the market between two readings of the same Google Shopping search (competitor pricing phase 2).

Pure functions on the offers of a reading and the one before it (app/price_position.py works on one reading): no database, no network.
Four kinds of change, each a statement about the offers, never advice to change a price:

  undercut        the cheapest comparable offer is now at least UNDERCUT_MIN_PCT below the client's price, and in the previous reading it was not
  market_moved    the typical (median) price moved by at least MARKET_MOVED_MIN_PCT either way
  cheapest_gone   the seller who had the cheapest offer last time is not among the offers now
  market_lost     there were enough comparable offers before and there are not now

The plan (docs/COMPETITOR_PRICING_PLAN.md section 8) also lists "the cheapest seller goes out of stock". The search results carry no stock
status, so `cheapest_gone` says only that the offer disappeared; the stock itself is read from each competitor listing's own page since
2026-10-14 (app/stock_checks.py, kind competitor_out_of_stock).

Rules about confidence: a reading with few offers or sellers ("low", app/price_position.py) is not used to claim a change in either direction,
and nothing is compared across currencies. A change needs a previous reading to compare with, so a product's first reading raises nothing.
"""

from __future__ import annotations

from app.price_position import summarize, usable_offers

UNDERCUT_MIN_PCT = 5.0  # a competitor must be at least this far below the client's price
MARKET_MOVED_MIN_PCT = 10.0  # the median must move by at least this
KINDS = ("undercut", "market_moved", "cheapest_gone", "market_lost", "competitor_out_of_stock", "competitor_discount",  # app/stock_checks.py, app/deals.py
         "competitor_price_drop", "competitor_back_in_stock", "new_competitor_product")  # competitor stores, app/competitor_stores.py
_SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "AUD": "A$", "CAD": "CA$"}


def money(amount: float, currency: str | None) -> str:
    """The same text the web app shows (lib/utils.ts formatCurrency, en-US): "$1,254.99", "A$5.00", and the code first for the rest ("CHF 5.00")."""
    symbol = _SYMBOLS.get(currency or "")
    return f"{symbol}{amount:,.2f}" if symbol else f"{currency or ''} {amount:,.2f}".strip()


def _cheapest(kept: list[dict]) -> dict:
    return min(kept, key=lambda o: o["price"])


def detect(previous: list[dict] | None, latest: list[dict], own_price: float | None, own_currency: str | None) -> list[dict]:
    """[{"kind", "headline", "details"}] for what changed from `previous` to `latest` (offers as stored in merchant_search_prices)."""
    if previous is None:
        return []
    before, after = summarize(previous, own_price, own_currency), summarize(latest, own_price, own_currency)
    if before["state"] != "ready":
        return []  # nothing comparable before it: no change can be claimed
    if after["state"] != "ready":
        if before["market"]["confidence"] == "low":
            return []  # a market that was already thin is not "lost"
        now = len(usable_offers(latest)[0])
        return [{
            "kind": "market_lost",
            "headline": f"Only {now} comparable offers are found now (there were {before['market']['offers_used']}), not enough to compare your price.",
            "details": {"offers_before": before["market"]["offers_used"], "offers_now": now},
        }]
    old, new = before["market"], after["market"]
    currency = new["currency"]
    if old["currency"] != currency or "low" in (old["confidence"], new["confidence"]):
        return []

    events: list[dict] = []
    pct = round(100 * (new["median"] / old["median"] - 1), 1)
    if abs(pct) >= MARKET_MOVED_MIN_PCT:
        events.append({
            "kind": "market_moved",
            "headline": f"The typical price moved {'up' if pct > 0 else 'down'} {abs(pct):g}%, from {money(old['median'], currency)} to {money(new['median'], currency)}.",
            "details": {"pct": pct, "from_median": old["median"], "to_median": new["median"], "currency": currency, "offers_used": new["offers_used"]},
        })

    _, kept_old, _ = usable_offers(previous)
    _, kept_new, _ = usable_offers(latest)
    cheapest_old, cheapest_new = _cheapest(kept_old), _cheapest(kept_new)

    if own_price and own_price > 0 and (not own_currency or own_currency == currency):
        limit = own_price * (1 - UNDERCUT_MIN_PCT / 100)
        if cheapest_new["price"] < limit <= cheapest_old["price"]:
            gap = round(100 * (own_price - cheapest_new["price"]) / own_price, 1)
            seller = cheapest_new.get("seller")
            events.append({
                "kind": "undercut",
                "headline": f"{seller or 'A seller'} lists a similar product at {money(cheapest_new['price'], currency)}, {gap:g}% below your {money(own_price, currency)}.",
                "details": {"seller": seller, "price": cheapest_new["price"], "own_price": float(own_price), "gap_pct": gap,
                            "currency": currency, "offers_used": new["offers_used"]},
            })

    gone = cheapest_old.get("seller")
    if gone and gone not in {o.get("seller") for o in latest}:
        events.append({
            "kind": "cheapest_gone",
            "headline": f"The cheapest competitor, {gone} at {money(cheapest_old['price'], currency)}, is no longer among the offers. "
                        f"The lowest now is {money(cheapest_new['price'], currency)}.",
            "details": {"seller": gone, "price": cheapest_old["price"], "new_lowest": cheapest_new["price"], "currency": currency},
        })
    return events


def _number(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def rule_wants(rule_json: dict, kind: str, details: dict) -> bool:
    """Whether an alert rule {"metric": "price_event", "kinds": [optional], "undercut_pct": n, "market_moved_pct": n} sends this event.
    A rule can ask for a bigger gap or move than the built-in minimum, never a smaller one: the event does not exist below it."""
    kinds = rule_json.get("kinds")
    if kinds and kind not in kinds:
        return False
    if kind == "undercut":
        return _number(details.get("gap_pct")) >= _number(rule_json.get("undercut_pct"))
    if kind == "market_moved":
        return abs(_number(details.get("pct"))) >= _number(rule_json.get("market_moved_pct"))
    return True
