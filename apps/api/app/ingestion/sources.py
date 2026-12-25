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
engine writes them into staged_raw_signals.source, and app/tasks/staged_ingestion.py /
app/routers/admin_sources.py both need the exact same values, so they
live here once rather than as string literals duplicated in both places.
"""

SOURCE_GOOGLE_TRENDS = "google_trends"
SOURCE_DATAFORSEO_KEYWORDS = "dataforseo_keywords"
SOURCE_APIFY_REDDIT = "apify_reddit"
SOURCE_APIFY_INSTAGRAM = "apify_instagram"
SOURCE_APIFY_TIKTOK = "apify_tiktok"
SOURCE_APIFY_X = "apify_x"
SOURCE_APIFY_YOUTUBE = "apify_youtube"
SOURCE_APIFY_PINTEREST = "apify_pinterest"
SOURCE_APIFY_THREADS = "apify_threads"
SOURCE_FIRECRAWL_STORE = "firecrawl_store"  # competitor stores read through Firecrawl Cloud (migration 0091): "new at <store>" signals
# The product scraper's daily feed (repo product-scraper, read by the engine's app/connectors/scrape_feed.py, migration 0096):
# its own direct reads of public pages, one name per scraper source.
SOURCE_SCRAPE_GENERIC_PRODUCT = "scrape_generic_product"  # the team's product listing projects (signals only: price drops, stock-outs)
SOURCE_SCRAPE_AMAZON_CHARTS = "scrape_amazon_charts"  # Amazon New Releases / Best Sellers (rank climbs, new on chart)
SOURCE_SCRAPE_YOUTUBE_SEARCH = "scrape_youtube_search"  # this week's YouTube uploads per keyword
SOURCE_SCRAPE_PINTEREST_TRENDS = "scrape_pinterest_trends"  # Pinterest's top trending searches
SOURCE_SCRAPE_SEARCH = "scrape_search"  # the day's keywords on the top shopping sites of each market (migration 0100)
SOURCE_SCRAPE_AMAZON_PRODUCTS = "scrape_amazon_products"  # product pages of the Best Sellers' top 10 (migration 0106): BSR, bought
SOURCE_SCRAPE_META_ADS = "scrape_meta_ads"  # active Meta ads per keyword (migration 0107): fills meta_ad_counts and meta_top_ads, not raw signals
SOURCE_SCRAPE_SITE_BESTSELLERS = "scrape_site_bestsellers"  # other sites' best-selling lists per department (migration 0111)
SOURCE_SCRAPE_SOCIAL_PROFILES = "scrape_social_profiles"  # tracked public accounts (migration 0121): fills social_account_snapshots, not raw signals
SOURCE_PINTEREST = "pinterest"  # family label only (no collector has this name)

# Collectors removed 2026-10-03 (migrations 0043, 0044): reddit (official
# API, access rejected), youtube (Data API), keyword_planner, etsy, slack,
# apify_facebook, apify_snapchat, ebay. The three names below stay only as the
# family labels in SOURCE_FAMILIES.
SOURCE_REDDIT = "reddit"
SOURCE_YOUTUBE = "youtube"
SOURCE_KEYWORD_PLANNER = "keyword_planner"

ENGINE_SOURCES = (
    SOURCE_GOOGLE_TRENDS,
    SOURCE_DATAFORSEO_KEYWORDS,
    SOURCE_APIFY_REDDIT,
    SOURCE_APIFY_INSTAGRAM,
    SOURCE_APIFY_TIKTOK,
    SOURCE_APIFY_X,
    SOURCE_APIFY_YOUTUBE,
    SOURCE_APIFY_PINTEREST,
    SOURCE_APIFY_THREADS,
    SOURCE_FIRECRAWL_STORE,
    SOURCE_SCRAPE_GENERIC_PRODUCT,
    SOURCE_SCRAPE_AMAZON_CHARTS,
    SOURCE_SCRAPE_YOUTUBE_SEARCH,
    SOURCE_SCRAPE_PINTEREST_TRENDS,
    SOURCE_SCRAPE_SEARCH,
    SOURCE_SCRAPE_AMAZON_PRODUCTS,
    SOURCE_SCRAPE_META_ADS,
    SOURCE_SCRAPE_SITE_BESTSELLERS,
    SOURCE_SCRAPE_SOCIAL_PROFILES,
)

# Connectors can observe the SAME underlying platform through different
# access paths (an official API vs an Apify scraper; DataForSEO vs Google
# Ads itself). The official ones are gone, so today these entries only
# matter for old rows already in raw_signals, and they keep the rule
# working if a second path is ever added. For BR-001's "confirmed by >= N sources" rule and for
# source_count/source_breadth, those must count as ONE source — otherwise
# a single Reddit thread picked up by both connectors would "confirm"
# itself. Anything not listed here is its own family.
SOURCE_FAMILIES = {
    SOURCE_APIFY_REDDIT: SOURCE_REDDIT,
    SOURCE_APIFY_YOUTUBE: SOURCE_YOUTUBE,
    SOURCE_DATAFORSEO_KEYWORDS: SOURCE_KEYWORD_PLANNER,
    # The scraper reads YouTube and Pinterest itself; Apify reads them too. One platform, one family.
    SOURCE_SCRAPE_YOUTUBE_SEARCH: SOURCE_YOUTUBE,
    SOURCE_SCRAPE_PINTEREST_TRENDS: SOURCE_PINTEREST,
    SOURCE_APIFY_PINTEREST: SOURCE_PINTEREST,
}


def source_family(source: str) -> str:
    return SOURCE_FAMILIES.get(source, source)


def distinct_source_families(sources) -> set[str]:
    return {source_family(s) for s in sources}
