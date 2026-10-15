"""When to scale ad spend and when to pull back, per catalogue product, from the demand signals the Analysis table already has. We have no
ad data (spend, clicks, sales from ads), so this cannot show a return on ad spend; it says whether demand, stock and price favour spending
more, and why. A pure function on one product's insight row (app/insights.py build_insights), so it is tested without a database.

  pull back  stock runs out before new stock can arrive (restock risk CRITICAL: ads would sell what cannot be replaced),
             or demand is falling (Google interest down FALLING or more over 4 weeks, or a seasonal dip ahead)
  scale up   demand is rising (Google interest up RISING or more, a seasonal ramp ahead, or a matched trend says act now),
             with stock to sell and a price not above the market (ads convert worse when buyers see it cheaper elsewhere)
  hold       anything else, including rising demand held back by stock or price
Too few searches (Google interest averaging under LOW_LEVEL) make the 4-week change noise, so it is not used then.
"""

from __future__ import annotations

import statistics

RISING, FALLING = 0.20, -0.20  # Google interest's 4-week change (a fraction) that counts as rising / falling demand
LOW_LEVEL = 10  # average weekly Google interest under this: the change is noise (apps/web lib/marketCard LOW_SEARCH_LEVEL)


def ad_guidance(row: dict) -> dict | None:
    """{"action": scale_up | hold | pull_back, "reasons": [...]} for one product, None when nothing is known about its demand or stock."""
    market, seasonal, restock, price, opportunity = row.get("market"), row.get("seasonal"), row.get("restock"), row.get("price"), row.get("opportunity") or {}
    momentum = market.get("momentum_4w") if market else None
    curve = (market or {}).get("curve") or []
    if momentum is not None and curve and statistics.fmean(curve[-12:]) < LOW_LEVEL:
        momentum = None  # too few searches for the change to mean anything
    signal = (seasonal or {}).get("signal")
    risk = (restock or {}).get("risk_level")
    position = (price or {}).get("position")
    if momentum is None and signal not in ("ramp", "dip") and risk is None and opportunity.get("best_action") is None:
        return None

    falling, rising, held = [], [], []
    if risk == "CRITICAL":
        falling.append("stock runs out before new stock can arrive: ads would sell what you cannot replace")
    if momentum is not None and momentum <= FALLING:
        falling.append(f"Google interest down {abs(momentum):.0%} over 4 weeks")
    if signal == "dip":
        falling.append(f"searches usually dip in {seasonal.get('stretch') or 'the coming months'}")
    if momentum is not None and momentum >= RISING:
        rising.append(f"Google interest up {momentum:.0%} over 4 weeks")
    if signal == "ramp":
        rising.append(f"searches usually rise in {seasonal.get('stretch') or 'the coming months'}")
    if opportunity.get("best_action") == "ACT_NOW":
        rising.append(f"a matched trend says act now ({opportunity.get('top_trend') or 'trend'})")
    if risk == "WARNING":
        held.append("stock is getting low: more ads could run it out")
    if position == "high":
        held.append("your price is above the market: ads convert worse when buyers find it cheaper")

    if falling:
        return {"action": "pull_back", "reasons": falling}
    if rising and not held:
        return {"action": "scale_up", "reasons": rising}
    reasons = rising + held or ["demand, stock and price give no reason to change spend"]
    return {"action": "hold", "reasons": reasons}
