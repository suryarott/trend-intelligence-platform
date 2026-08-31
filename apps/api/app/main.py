from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import alerts, auth, business_profiles, opportunities, organizations, products, trends

app = FastAPI(title="Trend Intelligence API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(organizations.router)
app.include_router(business_profiles.router)
app.include_router(products.router)
app.include_router(trends.router)
app.include_router(opportunities.router)
app.include_router(alerts.router)


@app.get("/health")
async def health():
    return {"status": "ok", "environment": settings.environment}
