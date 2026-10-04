"""The markets competitor prices can be read in.

Each is a Google Shopping location + language and the currency prices come back in.
Prices are never converted between currencies. Only markets that passed the phase 0
data check (docs/COMPETITOR_PRICING_PHASE0.md: 10 of 10 products returned 40+ priced
offers) are listed; Germany is searched in German, so a German client's search phrase
should be German. A market is usable only while it is also in
settings.competitor_pricing_markets.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import settings


@dataclass(frozen=True)
class Market:
    country: str
    location_code: int
    language_code: str
    currency: str


MARKETS = {
    m.country: m
    for m in (
        Market("US", 2840, "en", "USD"),
        Market("UK", 2826, "en", "GBP"),
        Market("IN", 2356, "en", "INR"),
        Market("DE", 2276, "de", "EUR"),
    )
}


def enabled_markets() -> list[str]:
    return [c.strip().upper() for c in settings.competitor_pricing_markets.split(",") if c.strip().upper() in MARKETS]


def market_for(country: str | None) -> Market | None:
    """The organization's market, or None when its country isn't switched on yet."""
    code = (country or "US").upper()
    return MARKETS[code] if code in enabled_markets() else None
