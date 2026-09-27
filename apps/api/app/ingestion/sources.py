"""Canonical source-name constants for the sources produced by the
separate `ingestion-engine` service (apps/ingestion-engine/) — moved out
of this app's own app/connectors/ + app/ingestion/ as of the
ingestion-engine split (migration 0017; amazon/tiktok added by migration
0018 then removed by migration 0021; youtube by migration 0019;
keyword_planner by migration 0020; ebay/etsy added by migration 0021,
replacing amazon/tiktok — see that migration's own docstring and
apps/ingestion-engine's router.py for why: the omkarcloud-hosted vendor
APIs and the Botasaurus anti-detect fetch tier were both dropped the same
day). These strings are the contract between the two services: the
engine writes them into staged_raw_signals.source (and, for ebay,
staged_products.source too), and app/tasks/staged_ingestion.py /
app/routers/admin_sources.py both need the exact same values, so they
live here once rather than as string literals duplicated in both places.
"""

SOURCE_GOOGLE_TRENDS = "google_trends"
SOURCE_REDDIT = "reddit"
SOURCE_WEB_SCRAPING = "web_scraping"
SOURCE_YOUTUBE = "youtube"
SOURCE_KEYWORD_PLANNER = "keyword_planner"
SOURCE_EBAY = "ebay"
SOURCE_ETSY = "etsy"
SOURCE_DATAFORSEO_KEYWORDS = "dataforseo_keywords"
SOURCE_APIFY_REDDIT = "apify_reddit"
SOURCE_APIFY_INSTAGRAM = "apify_instagram"
SOURCE_APIFY_TIKTOK = "apify_tiktok"
SOURCE_APIFY_X = "apify_x"
SOURCE_APIFY_FACEBOOK = "apify_facebook"
SOURCE_APIFY_YOUTUBE = "apify_youtube"
SOURCE_APIFY_PINTEREST = "apify_pinterest"
SOURCE_APIFY_THREADS = "apify_threads"
SOURCE_APIFY_SNAPCHAT = "apify_snapchat"
SOURCE_SLACK = "slack"

ENGINE_SOURCES = (
    SOURCE_GOOGLE_TRENDS,
    SOURCE_REDDIT,
    SOURCE_WEB_SCRAPING,
    SOURCE_YOUTUBE,
    SOURCE_KEYWORD_PLANNER,
    SOURCE_EBAY,
    SOURCE_ETSY,
    SOURCE_DATAFORSEO_KEYWORDS,
    SOURCE_APIFY_REDDIT,
    SOURCE_APIFY_INSTAGRAM,
    SOURCE_APIFY_TIKTOK,
    SOURCE_APIFY_X,
    SOURCE_APIFY_FACEBOOK,
    SOURCE_APIFY_YOUTUBE,
    SOURCE_APIFY_PINTEREST,
    SOURCE_APIFY_THREADS,
    SOURCE_APIFY_SNAPCHAT,
    SOURCE_SLACK,
)

# Several connectors observe the SAME underlying platform through a
# different access path: the official Reddit API vs an Apify Reddit
# scraper, the YouTube Data API vs an Apify YouTube scraper, Google Ads
# Keyword Planner vs DataForSEO (which resells the same Google Ads search
# volume). For BR-001's "confirmed by >= N sources" rule and for
# source_count/source_breadth, those must count as ONE source — otherwise
# a single Reddit thread picked up by both connectors would "confirm"
# itself. Anything not listed here is its own family.
SOURCE_FAMILIES = {
    SOURCE_APIFY_REDDIT: SOURCE_REDDIT,
    SOURCE_APIFY_YOUTUBE: SOURCE_YOUTUBE,
    SOURCE_DATAFORSEO_KEYWORDS: SOURCE_KEYWORD_PLANNER,
}


def source_family(source: str) -> str:
    return SOURCE_FAMILIES.get(source, source)


def distinct_source_families(sources) -> set[str]:
    return {source_family(s) for s in sources}
