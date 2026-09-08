"""Canonical source-name constants for the sources produced by the
separate `ingestion-engine` service (apps/ingestion-engine/) — moved out
of this app's own app/connectors/ + app/ingestion/ as of the
ingestion-engine split (migration 0017; amazon/tiktok added by migration
0018; youtube by migration 0019; keyword_planner by migration 0020).
These strings are the contract between the two services: the engine
writes them into staged_raw_signals.source (and, for amazon, staged_
products.source too), and app/tasks/staged_ingestion.py /
app/routers/admin_sources.py both need the exact same values, so they
live here once rather than as string literals duplicated in both places.
"""

SOURCE_GOOGLE_TRENDS = "google_trends"
SOURCE_REDDIT = "reddit"
SOURCE_WEB_SCRAPING = "web_scraping"
SOURCE_AMAZON = "amazon"
SOURCE_TIKTOK = "tiktok"
SOURCE_YOUTUBE = "youtube"
SOURCE_KEYWORD_PLANNER = "keyword_planner"

ENGINE_SOURCES = (
    SOURCE_GOOGLE_TRENDS,
    SOURCE_REDDIT,
    SOURCE_WEB_SCRAPING,
    SOURCE_AMAZON,
    SOURCE_TIKTOK,
    SOURCE_YOUTUBE,
    SOURCE_KEYWORD_PLANNER,
)
