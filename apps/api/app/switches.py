"""Platform on/off switches an admin flips from the Admin screen (table platform_switches, migration 0060), so a runaway
cost can be stopped without a deploy. A switch with no row is on; one that cannot be read is on too, with a loud log,
because the same database being down stops everything else anyway and a guard must not switch the product off by accident."""

import logging

from sqlalchemy import select

from app.models import PlatformSwitch

logger = logging.getLogger(__name__)

ANALYSIS = "onboarding_analysis"
AMAZON = "amazon_snapshots"
AMAZON_REVIEWS = "amazon_reviews"
AMAZON_BESTSELLERS = "amazon_bestsellers"
FIRECRAWL = "firecrawl"
FLIPKART = "flipkart"
SCRAPE_FEED = "scrape_feed"
RANK_NEW_PHRASES = "rank_tracker_new_phrases"
GOOGLE_RANKS = "google_rank_tracker"
META_ADS = "meta_ads"
LABELS = {
    ANALYSIS: "Upload analysis: the paid market data collected when a client uploads products",
    AMAZON: "Amazon snapshots: the weekly paid read of Amazon's results for each client phrase (about $0.003 a phrase)",
    AMAZON_REVIEWS: "Amazon reviews: a paid read of 40 recent reviews of a phrase's best seller, every two months per phrase (about $0.04 a phrase)",
    AMAZON_BESTSELLERS: "Amazon best sellers: a weekly paid read of the top 30 of 22 Amazon charts (about $2 a week in all)",
    FIRECRAWL: "Competitor stores: loading the product scraper's weekly reads of the approved store domains (its own fetch is free; Firecrawl credits only for a blocked page or AI extraction)",
    FLIPKART: "Flipkart listings: the weekly read of Flipkart category pages for the India market (our own fetch, free)",
    RANK_NEW_PHRASES: "Rank tracker, new phrases: read the phrases clients track beyond their own products on Amazon (about $0.003 a phrase a read, weekly unless set daily)",
    GOOGLE_RANKS: "Google rank tracker: the weekly paid read of Google's top 30 for the phrases of clients that set their website (about $0.0018 a phrase a read)",
    META_ADS: "Meta ads: the weekly paid search of the Meta Ad Library for the brands advertising each client phrase, through treg (about $0.002 a phrase)",
    SCRAPE_FEED: "Product scraper feed: the daily read of our own scraper's files in S3 (Amazon charts, YouTube, Pinterest, signals; free)",
}


async def is_on(db, name: str) -> bool:
    try:
        enabled = await db.scalar(select(PlatformSwitch.enabled).where(PlatformSwitch.name == name))
    except Exception:  # noqa: BLE001
        logger.exception("could not read the %s switch: treating it as on", name)
        return True
    return True if enabled is None else enabled
