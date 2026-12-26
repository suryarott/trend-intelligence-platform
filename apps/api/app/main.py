from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.config import settings
from app.rate_limit import limiter
from app.routers import (
    admin_alerts,
    admin_creators,
    admin_market_data,
    admin_stores,
    admin_dashboard,
    admin_data_sufficiency,
    admin_forecast_rules,
    admin_ingestion,
    admin_monitoring,
    admin_organizations,
    admin_outcomes,
    admin_ask,
    admin_pilot_metrics,
    admin_scoring_rules,
    admin_sources,
    admin_switches,
    admin_trends,
    alerts,
    auth,
    business_profiles,
    deals,
    demand_events,
    discovery,
    integrations_shopify,
    keywords,
    news,
    opportunities,
    forecasting,
    purchase_orders,
    results,
    organizations,
    pipeline,
    pricing,
    pricing_overview,
    product_momentum,
    products,
    market_discovery,
    ask,
    rank_tracker,
    suppliers,
    team,
    billing,
    reports,
    research,
    sales,
    trends,
    upside,
)

# In production the interactive docs and the OpenAPI schema are not served: they list every route to anyone who asks. Local and test runs keep them.
_DOCS = {} if settings.environment != "production" else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="Trend Intelligence API", version="0.1.0", **_DOCS)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_allowed_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(organizations.router)
app.include_router(business_profiles.router)
app.include_router(products.router)
app.include_router(product_momentum.router)
app.include_router(pricing.router)
app.include_router(pricing_overview.router)
app.include_router(forecasting.router)
app.include_router(purchase_orders.router)
app.include_router(results.router)
app.include_router(demand_events.router)
app.include_router(pipeline.router)
app.include_router(trends.router)
app.include_router(opportunities.router)
app.include_router(alerts.router)
app.include_router(reports.router)
app.include_router(research.router)
app.include_router(news.router)
app.include_router(discovery.router)
app.include_router(upside.router)
app.include_router(market_discovery.router)
app.include_router(suppliers.router)
app.include_router(deals.router)
app.include_router(keywords.router)
app.include_router(rank_tracker.router)
app.include_router(sales.router)
app.include_router(admin_dashboard.router)
app.include_router(admin_creators.router)
app.include_router(admin_market_data.router)
app.include_router(admin_stores.router)
app.include_router(admin_alerts.router)
app.include_router(admin_organizations.router)
app.include_router(admin_trends.router)
app.include_router(admin_sources.router)
app.include_router(admin_switches.router)
app.include_router(admin_ingestion.router)
app.include_router(admin_scoring_rules.router)
app.include_router(admin_forecast_rules.router)
app.include_router(admin_data_sufficiency.router)
app.include_router(admin_pilot_metrics.router)
app.include_router(admin_ask.router)
app.include_router(admin_outcomes.router)
app.include_router(admin_monitoring.router)
app.include_router(admin_monitoring.audit_router)
app.include_router(integrations_shopify.router)
app.include_router(team.router)
app.include_router(billing.router)
app.include_router(ask.router)


@app.get("/health")
async def health():
    return {"status": "ok", "environment": settings.environment}
