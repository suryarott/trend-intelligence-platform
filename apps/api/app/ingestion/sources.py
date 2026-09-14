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

ENGINE_SOURCES = (
    SOURCE_GOOGLE_TRENDS,
    SOURCE_REDDIT,
    SOURCE_WEB_SCRAPING,
    SOURCE_YOUTUBE,
    SOURCE_KEYWORD_PLANNER,
    SOURCE_EBAY,
    SOURCE_ETSY,
    SOURCE_DATAFORSEO_KEYWORDS,
)
