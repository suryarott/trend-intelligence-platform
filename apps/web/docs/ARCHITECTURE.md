# Nexsys Trend Intelligence — System Architecture

## Overview

Nexsys is a three-service architecture:

```mermaid
flowchart LR
    subgraph client["Client Layer"]
        WEB["Next.js 15<br/>Premium Dashboard"]
    end

    subgraph api_layer["API Layer"]
        API["FastAPI<br/>REST + Auth + Scoring"]
    end

    subgraph data["Data Layer"]
        PG["PostgreSQL 16<br/>+ pgvector"]
        REDIS["Redis 7<br/>Celery Broker"]
    end

    subgraph ingestion["Ingestion Layer"]
        IE["Ingestion Engine<br/>Celery Workers"]
        BEAT["Celery Beat<br/>Scheduler"]
    end

    subgraph external["External Sources"]
        GT["Google Trends"]
        DS["DataForSEO API"]
        WWW["Web (httpx/Playwright)"]
    end

    WEB --> API
    API --> PG
    API --> REDIS
    IE --> PG
    IE --> REDIS
    BEAT --> REDIS
    IE --> GT
    IE --> DS
    IE --> WWW
```

## Data Flow

### Ingestion Pipeline (every 30min–2hr)

1. **Celery Beat** triggers `run_google_trends`, `run_scrape`, `run_dataforseo_keywords`
2. **Router Agent** classifies each scrape target (static vs JS, known parser vs LLM)
3. **Fetch** retrieves HTML (httpx/Playwright per routing decision)
4. **Extract** parses products (named parser or Crawl4AI + LLM fallback)
5. **QA Agent** validates records, quarantines failures
6. **Insert** writes to `staged_raw_signals` / `staged_products`

### API Processing (every 30min)

1. `staged_ingestion.py` reads staging tables
2. Clusters signals into `trends` (embeddings + pgvector similarity)
3. Scores trend relevance per organization (LLM)
4. Generates opportunities with actions (ACT_NOW / TEST / MARKET / MONITOR / IGNORE)
5. Fires alerts per configured rules

### Frontend Consumption

1. Dashboard shows top opportunities + trend distribution
2. Trends Explorer provides filterable trend table with lifecycle stages
3. Product Catalog links products to relevant trends
4. Admin console manages targets, quarantine, scoring rules, sources

## Database Schema (Key Tables)

| Table | Owner | Purpose |
|-------|-------|---------|
| `users`, `organizations` | API | Multi-tenant auth |
| `trends`, `trend_signals` | API | Clustered trend data |
| `products`, `product_trend_mappings` | API | Catalog + trend links |
| `opportunities` | API | Scored trend×org recommendations |
| `alert_rules`, `alert_history` | API | Notification system |
| `scoring_rules` | API | Configurable scoring weights |
| `staged_raw_signals` | Ingestion | Staging table (write: ingestion, read: API) |
| `staged_products` | Ingestion | Staging table (write: ingestion, read: API) |
| `scrape_targets` | Ingestion | Target registry (write: API admin, read: ingestion) |
| `quarantine` | Ingestion | Failed extractions (write: ingestion, read: API admin) |

## Security Model

- **Role-based access**: `super_admin`, `platform_admin`, `client_user`
- **Tenant isolation**: All client queries scoped by `organization_id`
- **DB roles**: `app_user` (API), `app_ingestion` (ingestion engine), `app_admin` (migrations)
- **Staging table contract**: Ingestion writes, API reads — no cross-writes
