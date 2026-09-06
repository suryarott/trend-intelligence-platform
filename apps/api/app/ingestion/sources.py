"""Canonical source-name constants for the sources produced by the
separate `ingestion-engine` service (apps/ingestion-engine/) — moved out
of this app's own app/connectors/ + app/ingestion/ as of the
ingestion-engine split (migration 0017). These three strings are the
contract between the two services: the engine writes them into
staged_raw_signals.source, and app/tasks/staged_ingestion.py /
app/routers/admin_sources.py both need the exact same values, so they
live here once rather than as string literals duplicated in both places.
"""

SOURCE_GOOGLE_TRENDS = "google_trends"
SOURCE_REDDIT = "reddit"
SOURCE_WEB_SCRAPING = "web_scraping"

ENGINE_SOURCES = (SOURCE_GOOGLE_TRENDS, SOURCE_REDDIT, SOURCE_WEB_SCRAPING)
