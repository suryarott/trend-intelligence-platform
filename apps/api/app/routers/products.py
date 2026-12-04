"""§9/§10 Catalog — manual product CRUD plus CSV bulk upload.

LLM attribute extraction (category + tags) runs inline for a manual
create and inside the Celery worker (app/tasks/catalog.py) for CSV rows.
Both call sites treat extraction failure as non-fatal — a bad Anthropic
call must not block adding the product itself, only leave category/tags
empty (see each try/except below and the worker task's docstring).
"""

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field, computed_field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.catalog_fields import SUPPLIER_MAX, check_launch_date, clean_fsn, clean_image_url, clean_sku, clean_supplier, decode_csv_bytes
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.search_phrase import check_client_phrase, phrase_of, with_client_phrase
from app.scrape_jobs import live_data, queue_live_read
from app.connectors.dataforseo_merchant import MerchantAPI, MerchantNotConfiguredError
from app.db import get_db
from app.llm import CATEGORY_TAXONOMY, get_llm_client
from app.models import (
    CatalogUpload,
    KeywordMarketTrend,
    Opportunity,
    Organization,
    Product,
    ProductDemandSignal,
    ProductEnrichment,
    ProductInventory,
    PurchaseRecommendation,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
)
from app.plan_limits import require_product_room
from app.stock import clear_stock, record_stock
from app.tasks.catalog import INVENTORY_FIELDS, parse_catalog_csv, save_inventory
from app.tasks.sales import link_unmatched_sales
from app.tasks.product_enrichment import (
    EnrichmentLimitError,
    advance as advance_enrichment,
    select_listing,
    start_enrichment,
)

router = APIRouter(prefix="/products", tags=["products"])


class ProductResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    category: str | None
    tags: list[str] | None
    # §27.12 Product Detail: "Attributes: use_case[hydration,fitness],
    # material[steel]" — the §17 step 1 set extract_attributes() writes,
    # not previously exposed over HTTP (only category/tags were).
    attributes: dict | None
    source: str
    status: str
    # §10's "SKU / external ID" — added migration 0024 alongside
    # sales_history, so a sales-upload row can be matched to a product by
    # SKU (app/tasks/sales.py). Optional, same as §10 specifies.
    sku: str | None
    image_url: str | None = None  # migration 0039
    price: float | None = None  # migration 0046, USD
    launch_date: date | None = None  # migration 0105
    flipkart_fsn: str | None = None  # migration 0108: the client's own Flipkart listing (India)

    @computed_field
    @property
    def search_phrase(self) -> str | None:
        """What the collectors search for this product (app/search_phrase.py)."""
        return phrase_of(self.name, self.attributes)

    class Config:
        from_attributes = True


class ProductCreateRequest(BaseModel):
    name: str
    description: str | None = None
    sku: str | None = None
    image_url: str | None = None
    price: float | None = Field(default=None, ge=0)
    launch_date: date | None = None
    flipkart_fsn: str | None = None
    # The restock inputs, same limits as PATCH /products/{id}/inventory
    # (moq at least 1: it is the divisor of the order-quantity rounding).
    current_stock: int | None = Field(default=None, ge=0)
    avg_weekly_sell_through: float | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=0)
    safety_stock_days: int | None = Field(default=None, ge=0)
    moq: int | None = Field(default=None, ge=1)
    supplier: str | None = Field(default=None, max_length=SUPPLIER_MAX)
    unit_cost: float | None = Field(default=None, ge=0, le=10_000_000)  # what one unit costs the client to buy

    @field_validator("supplier")
    @classmethod
    def _supplier(cls, v):
        return clean_supplier(v)

    @field_validator("sku")
    @classmethod
    def _sku(cls, v):
        return clean_sku(v)

    @field_validator("flipkart_fsn")
    @classmethod
    def _flipkart_fsn(cls, v):
        return clean_fsn(v)

    @field_validator("image_url")
    @classmethod
    def _image_url(cls, v):
        return clean_image_url(v)

    @field_validator("launch_date")
    @classmethod
    def _launch_date(cls, v):
        return check_launch_date(v, datetime.now(timezone.utc).date())


class ProductUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    status: str | None = None
    sku: str | None = None
    image_url: str | None = None
    price: float | None = Field(default=None, ge=0)
    launch_date: date | None = None
    flipkart_fsn: str | None = None
    search_phrase: str | None = None  # stored in attributes, marked as the client's (app/search_phrase.py)

    @field_validator("sku")
    @classmethod
    def _sku(cls, v):
        return clean_sku(v)

    @field_validator("flipkart_fsn")
    @classmethod
    def _flipkart_fsn(cls, v):
        return clean_fsn(v)

    @field_validator("image_url")
    @classmethod
    def _image_url(cls, v):
        return clean_image_url(v)

    @field_validator("launch_date")
    @classmethod
    def _launch_date(cls, v):
        return check_launch_date(v, datetime.now(timezone.utc).date())

    @field_validator("search_phrase")
    @classmethod
    def _search_phrase(cls, v):
        return check_client_phrase(v)

    @field_validator("category")
    @classmethod
    def _category(cls, v):
        """One of the fixed categories trend matching compares (was any string: a typo matched nothing). The seller's own label
        is kept apart, in attributes.client_category."""
        if v is not None and v not in CATEGORY_TAXONOMY:
            raise ValueError(f"category must be one of: {', '.join(CATEGORY_TAXONOMY)}")
        return v


class CatalogUploadResponse(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    total_rows: int | None
    success_count: int
    error_count: int
    errors: list[dict] | None

    class Config:
        from_attributes = True


def _trigger_client_graph_rebuild(organization_id) -> None:
    """§16 "Update triggers: product added/removed/re-categorized".
    Imported here, not at module level: app.tasks.client_graph imports
    app.worker, which (via app.tasks.catalog) imports this router's own
    dependency chain back — a module-level import here is a genuine
    circular dependency, not just an ordering issue (hit for real the
    first time app.main tried to load).
    """
    from app.tasks.client_graph import build_client_graph_task

    build_client_graph_task.delay(str(organization_id))


async def _extract_attributes_best_effort(product: Product, text: str) -> None:
    try:
        attrs = await get_llm_client().extract_attributes(text)
        product.category = attrs["category"][0] if attrs.get("category") else None
        product.tags = attrs.get("tags") or None
        product.attributes = attrs
    except Exception:  # noqa: BLE001 — see module docstring: never blocks product creation
        pass


@router.get("", response_model=list[ProductResponse])
async def list_products(
    response: Response,
    limit: int = Query(500, ge=1, le=1000, description="Page size"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ProductResponse]:
    # RLS already scopes this to current_user's org with no explicit WHERE —
    # the belt-and-suspenders check that write paths need isn't relevant to
    # a plain SELECT.
    total = (
        await db.execute(select(func.count()).select_from(Product).where(Product.status != WATCH_STATUS))
    ).scalar_one()
    response.headers["X-Total-Count"] = str(total)
    result = await db.execute(
        select(Product).where(Product.status != WATCH_STATUS).order_by(Product.created_at.desc()).offset(offset).limit(limit)
    )
    return [ProductResponse.model_validate(p) for p in result.scalars().all()]


@router.post("", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreateRequest,
    # §34: "Upload/edit product catalog" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    await require_product_room(db, await db.get(Organization, current_user.organization_id))
    product = Product(
        organization_id=current_user.organization_id,
        name=payload.name,
        description=payload.description,
        sku=payload.sku,
        image_url=payload.image_url,
        price=payload.price,
        launch_date=payload.launch_date,
        flipkart_fsn=payload.flipkart_fsn,
        source="manual",
    )
    # Always asked, name alone included: without it the raw name became the search phrase ("Acme X200 Recovery Slide Black").
    await _extract_attributes_best_effort(product, "\n\n".join(t for t in (payload.name, payload.description) if t))
    db.add(product)
    await db.flush()
    await save_inventory(
        db, product.id, current_user.organization_id,
        {f: getattr(payload, f) for f in INVENTORY_FIELDS if getattr(payload, f) is not None},
        stock_source="manual",
    )
    if product.sku:
        # Sales uploaded before this SKU existed get attached to it now.
        await link_unmatched_sales(db, current_user.organization_id)
    await queue_live_read(db, product)  # its marketplaces read now, not at the next daily run
    await db.commit()
    # §16 "Update triggers: ... product added" — event-driven graph rebuild.
    _trigger_client_graph_rebuild(current_user.organization_id)
    # No db.refresh(): would open a new, tenant-context-free transaction and
    # get blocked by this table's RLS policy (SET LOCAL is transaction-scoped
    # — see app/db.py::set_tenant). expire_on_commit=False plus SQLAlchemy's
    # RETURNING-on-insert already populate id/created_at/etc. on `product`.
    return ProductResponse.model_validate(product)


@router.get("/catalog/uploads/{upload_id}", response_model=CatalogUploadResponse)
async def get_catalog_upload(
    upload_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CatalogUploadResponse:
    upload = await db.get(CatalogUpload, upload_id)
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Catalog upload not found")
    return CatalogUploadResponse.model_validate(upload)


@router.post("/catalog/upload", response_model=CatalogUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_catalog(
    file: UploadFile = File(...),
    # §34: "Upload/edit product catalog" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> CatalogUploadResponse:
    filename = file.filename or ""
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .csv files are accepted")

    csv_text = decode_csv_bytes(await file.read())  # UTF-8 (BOM or not) or Windows-1252, as Excel saves it

    upload = CatalogUpload(organization_id=current_user.organization_id, filename=filename, status="pending")
    db.add(upload)
    await db.commit()
    # No db.refresh() — see create_product() above for why that would fail
    # against this RLS-protected table post-commit.

    # The Celery worker is a separate process with its own DB connection —
    # the upload row above has to be committed before dispatch or the
    # worker's lookup in app/tasks/catalog.py races the commit.
    parse_catalog_csv.delay(str(upload.id), str(current_user.organization_id), csv_text)

    return CatalogUploadResponse.model_validate(upload)


# --- enrichment from Google Shopping (DataForSEO Merchant API) ---------------


class EnrichmentResponse(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    status: str  # searching | candidates_ready | fetching_details | done | dismissed | failed
    search_keyword: str
    candidates: list[dict] | None
    selected_listing_id: str | None
    details: dict | None
    error: str | None
    cost_usd: float
    created_at: datetime | None

    class Config:
        from_attributes = True


class EnrichmentStartRequest(BaseModel):
    keyword: str | None = Field(None, max_length=200, description="Search text; defaults to the product name")


class EnrichmentSelectRequest(BaseModel):
    listing_id: str


class EnrichmentBatchRequest(BaseModel):
    limit: int = Field(10, ge=1, le=25)


def _merchant_errors(exc: Exception) -> HTTPException:
    if isinstance(exc, MerchantNotConfiguredError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, EnrichmentLimitError):
        return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"DataForSEO: {exc}")


async def _latest_enrichment(db: AsyncSession, product_id: uuid.UUID) -> ProductEnrichment | None:
    return await db.scalar(
        select(ProductEnrichment)
        .where(ProductEnrichment.product_id == product_id)
        .order_by(ProductEnrichment.created_at.desc())
        .limit(1)
    )


@router.post("/enrichment/batch", response_model=list[EnrichmentResponse], status_code=status.HTTP_202_ACCEPTED)
async def start_enrichment_batch(
    payload: EnrichmentBatchRequest,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[EnrichmentResponse]:
    """Start Google Shopping lookups for products that have no picture and
    no lookup yet — each still needs the client to confirm its match."""
    already = select(ProductEnrichment.product_id)
    products = (
        (
            await db.execute(
                select(Product)
                .where(Product.image_url.is_(None), Product.status == "active", Product.id.not_in(already))
                .order_by(Product.created_at)
                .limit(payload.limit)
            )
        )
        .scalars()
        .all()
    )
    started = []
    try:
        api = MerchantAPI()
        for product in products:
            started.append(await start_enrichment(db, product, None, current_user.user_id, api))
    except Exception as exc:  # noqa: BLE001
        if not started:
            raise _merchant_errors(exc) from exc
        # Partial batch (e.g. hit the daily limit): keep what started.
    await db.commit()
    return [EnrichmentResponse.model_validate(e) for e in started]


@router.get("/{product_id}/enrichment", response_model=EnrichmentResponse | None)
async def get_enrichment(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EnrichmentResponse | None:
    """The product's latest lookup. If a DataForSEO task is outstanding,
    check it now (free) so results appear without waiting for the
    once-a-minute poller."""
    enrichment = await _latest_enrichment(db, product_id)
    if enrichment is None:
        return None
    if enrichment.status in ("searching", "fetching_details"):
        try:
            await advance_enrichment(db, enrichment, MerchantAPI())
            await db.commit()
        except Exception:  # noqa: BLE001 — the poller retries; never fail a status read
            await db.rollback()
            enrichment = await _latest_enrichment(db, product_id)
    return EnrichmentResponse.model_validate(enrichment)


@router.post("/{product_id}/enrichment", response_model=EnrichmentResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_product_enrichment(
    product_id: uuid.UUID,
    payload: EnrichmentStartRequest,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> EnrichmentResponse:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    try:
        enrichment = await start_enrichment(db, product, payload.keyword, current_user.user_id)
    except Exception as exc:  # noqa: BLE001
        raise _merchant_errors(exc) from exc
    await db.commit()
    return EnrichmentResponse.model_validate(enrichment)


@router.post("/{product_id}/enrichment/select", response_model=EnrichmentResponse)
async def select_product_listing(
    product_id: uuid.UUID,
    payload: EnrichmentSelectRequest,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> EnrichmentResponse:
    enrichment = await _latest_enrichment(db, product_id)
    if enrichment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No lookup for this product")
    try:
        await select_listing(db, enrichment, payload.listing_id)
    except Exception as exc:  # noqa: BLE001
        raise _merchant_errors(exc) from exc
    await db.commit()
    return EnrichmentResponse.model_validate(enrichment)


@router.post("/{product_id}/enrichment/dismiss", response_model=EnrichmentResponse)
async def dismiss_product_enrichment(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> EnrichmentResponse:
    """None of the suggested listings is this product."""
    enrichment = await _latest_enrichment(db, product_id)
    if enrichment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No lookup for this product")
    enrichment.status = "dismissed"
    await db.commit()
    return EnrichmentResponse.model_validate(enrichment)


@router.get("/{product_id}", response_model=ProductResponse)
async def get_product(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    return ProductResponse.model_validate(product)


class MappedTrendResponse(BaseModel):
    trend_id: uuid.UUID
    trend_name: str
    match_score: float


@router.get("/{product_id}/trend-mappings", response_model=list[MappedTrendResponse])
async def get_product_trend_mappings(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[MappedTrendResponse]:
    """§17 exit criteria's other half — the same mapping data
    GET /trends/{id} shows, from the product's side. RLS on
    trend_product_mapping already scopes this to the caller's own org.
    """
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    mappings = (
        await db.execute(
            select(TrendProductMapping, Trend.name)
            .join(Trend, Trend.id == TrendProductMapping.trend_id)
            .where(TrendProductMapping.product_id == product_id)
        )
    ).all()
    return [
        MappedTrendResponse(trend_id=m.trend_id, trend_name=name, match_score=m.match_score)
        for m, name in mappings
    ]


class ProductTrendResponse(MappedTrendResponse):
    # §27.12 Product Detail shows "Match 0.87  Opp 81" per mapped trend,
    # not just match_score — both are null when relevance/opportunity
    # scoring hasn't run for this (trend, org) pair yet (e.g. right after
    # a fresh product-trend mapping, before the next scoring cycle).
    opportunity: float | None
    action: str | None


@router.get("/{product_id}/trends", response_model=list[ProductTrendResponse])
async def get_product_trends(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ProductTrendResponse]:
    """§26/§27.12's literal path — same data as /trend-mappings plus the
    Opportunity score/action §27.12's wireframe also shows.
    /trend-mappings stays as-is for the existing smoke test.
    """
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    mappings = (
        await db.execute(
            select(TrendProductMapping, Trend.name)
            .join(Trend, Trend.id == TrendProductMapping.trend_id)
            .where(TrendProductMapping.product_id == product_id)
        )
    ).all()
    # Opportunity is per (trend, org), not per (trend, product) — looked up
    # separately per trend_id rather than joined into the query above,
    # since a trend can appear in `mappings` without ever clearing BR-006's
    # gate for an Opportunity row (mapping alone doesn't guarantee one).
    opp_by_trend = {
        row.trend_id: row
        for row in (
            await db.execute(
                select(Opportunity.trend_id, TrendRelevanceScore.opportunity, Opportunity.action)
                .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
                .where(Opportunity.trend_id.in_([m.trend_id for m, _ in mappings]))
            )
        ).all()
    }
    return [
        ProductTrendResponse(
            trend_id=m.trend_id,
            trend_name=name,
            match_score=m.match_score,
            opportunity=opp_by_trend[m.trend_id].opportunity if m.trend_id in opp_by_trend else None,
            action=opp_by_trend[m.trend_id].action if m.trend_id in opp_by_trend else None,
        )
        for m, name in mappings
    ]


class ProductInventoryResponse(BaseModel):
    """Addendum §42.1 — stock/sell-through/lead-time data a client has
    chosen to give this product. Fields stay nullable (see
    ProductInventory's model docstring): a product with no inventory row
    at all 404s here rather than returning a blank one.
    """

    product_id: uuid.UUID
    current_stock: int | None
    avg_weekly_sell_through: float | None
    lead_time_days: int | None
    safety_stock_days: int
    moq: int
    supplier: str | None = None
    unit_cost: float | None = None  # what one unit costs the client to buy, in the organization's currency (0088)
    stock_as_of: datetime | None = None  # when current_stock was counted (migration 0085)
    stock_source: str | None = None  # csv | manual | shopify; None = from before 0085

    class Config:
        from_attributes = True


class ProductInventoryUpdateRequest(BaseModel):
    # ge=0 on every field — a negative value here (e.g. a stray "-" typo)
    # would silently corrupt purchase_recommendation.py's math (a negative
    # lead_time_days trivially clears the CRITICAL risk-level check
    # regardless of actual coverage).
    current_stock: int | None = Field(default=None, ge=0)
    avg_weekly_sell_through: float | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=0)
    safety_stock_days: int | None = Field(default=None, ge=0)
    moq: int | None = Field(default=None, ge=0)
    supplier: str | None = Field(default=None, max_length=SUPPLIER_MAX)
    unit_cost: float | None = Field(default=None, ge=0, le=10_000_000)  # None clears it

    @field_validator("supplier")
    @classmethod
    def _supplier(cls, v):
        return clean_supplier(v)  # blank clears it


@router.get("/{product_id}/inventory", response_model=ProductInventoryResponse)
async def get_product_inventory(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProductInventoryResponse:
    inventory = await db.get(ProductInventory, product_id)
    if inventory is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No inventory data for this product yet")
    return ProductInventoryResponse.model_validate(inventory)


@router.patch("/{product_id}/inventory", response_model=ProductInventoryResponse)
async def update_product_inventory(
    product_id: uuid.UUID,
    payload: ProductInventoryUpdateRequest,
    # §34: "Upload/edit product catalog" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ProductInventoryResponse:
    """Get-or-create, unlike update_product — a product's first inventory
    edit has no prior row to PATCH onto (§42's own onboarding flow: the
    client adds this data after the product already exists).
    """
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    inventory = await db.get(ProductInventory, product_id)
    if inventory is None:
        inventory = ProductInventory(product_id=product_id, organization_id=current_user.organization_id)
        db.add(inventory)
    for field, value in payload.model_dump(exclude_unset=True).items():
        if field != "current_stock":
            setattr(inventory, field, value)
        elif value is None:
            clear_stock(inventory)
        else:
            db.add(record_stock(inventory, value, "manual"))
    await db.commit()
    return ProductInventoryResponse.model_validate(inventory)


class PurchaseRecommendationResponse(BaseModel):
    """Addendum §42.2 output — one row per active trend_product_mapping
    plus, if present, one routine (trend_id/trend_name null) row. Built
    manually rather than via model_validate: trend_name is joined in, not
    a column on purchase_recommendations itself (same reasoning as
    ProductTrendResponse above).
    """

    product_id: uuid.UUID
    trend_id: uuid.UUID | None
    trend_name: str | None
    demand_uplift_multiplier: float
    projected_demand_units: int
    safety_stock_units: int
    recommended_qty: int
    risk_level: str
    trend_driven: bool
    computed_at: str


def _to_purchase_recommendation_response(rec: PurchaseRecommendation, trend_name: str | None) -> PurchaseRecommendationResponse:
    return PurchaseRecommendationResponse(
        product_id=rec.product_id,
        trend_id=rec.trend_id,
        trend_name=trend_name,
        demand_uplift_multiplier=float(rec.demand_uplift_multiplier),
        projected_demand_units=rec.projected_demand_units,
        safety_stock_units=rec.safety_stock_units,
        recommended_qty=rec.recommended_qty,
        risk_level=rec.risk_level,
        trend_driven=rec.trend_driven,
        computed_at=rec.computed_at.isoformat(),
    )


@router.get("/{product_id}/purchase-recommendation", response_model=list[PurchaseRecommendationResponse])
async def get_product_purchase_recommendations(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[PurchaseRecommendationResponse]:
    """§42.5's Product Detail delta — every current recommendation for
    this product (trend-driven rows plus the routine one, if computed).
    Empty list, not 404, when compute_purchase_recommendations hasn't run
    for this product yet (missing inventory data, or no cycle since it
    was added) — the frontend shows its own "add inventory data" prompt
    for that case (§42.6).
    """
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    rows = (
        await db.execute(
            select(PurchaseRecommendation, Trend.name)
            .outerjoin(Trend, Trend.id == PurchaseRecommendation.trend_id)
            .where(PurchaseRecommendation.product_id == product_id)
            .order_by(PurchaseRecommendation.computed_at.desc())
        )
    ).all()
    return [_to_purchase_recommendation_response(rec, name) for rec, name in rows]


class ProductDemandSignalResponse(BaseModel):
    """Sprint 12 (docs/FORECASTING_ENGINE_PLAN.md §3.2) — the Phase-1
    DemandSignal, with its full evidence breakdown (BR-017: never a bare
    number). `signal_level` is the §2 cold-start fallback tier that
    actually produced this row — the frontend labels it honestly rather
    than presenting a category-level estimate as product-specific.
    """

    product_id: uuid.UUID
    trend_id: uuid.UUID | None
    trend_name: str | None
    demand_signal: float
    signal_level: str  # 'product' | 'category' | 'neutral_prior'
    opportunity_contribution: float | None
    search_volume_contribution: float | None
    category_contribution: float | None
    lifecycle_contribution: float | None
    confidence: float | None
    forecast_rules_version: str
    computed_at: str


def _to_demand_signal_response(row: ProductDemandSignal, trend_name: str | None) -> ProductDemandSignalResponse:
    return ProductDemandSignalResponse(
        product_id=row.product_id,
        trend_id=row.trend_id,
        trend_name=trend_name,
        demand_signal=float(row.demand_signal),
        signal_level=row.signal_level,
        opportunity_contribution=float(row.opportunity_contribution) if row.opportunity_contribution is not None else None,
        search_volume_contribution=float(row.search_volume_contribution) if row.search_volume_contribution is not None else None,
        category_contribution=float(row.category_contribution) if row.category_contribution is not None else None,
        lifecycle_contribution=float(row.lifecycle_contribution) if row.lifecycle_contribution is not None else None,
        confidence=float(row.confidence) if row.confidence is not None else None,
        forecast_rules_version=row.forecast_rules_version,
        computed_at=row.computed_at.isoformat(),
    )


@router.get("/{product_id}/demand-signal", response_model=list[ProductDemandSignalResponse])
async def get_product_demand_signal(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ProductDemandSignalResponse]:
    """Every current DemandSignal row for this product — one per active
    trend mapping (signal_level='product'), plus the category/neutral_prior
    fallback row when no mapping exists yet. Empty list, not 404, when
    apps/forecasting-engine's weekly job hasn't run for this product yet —
    same "no data yet is a normal state" convention as
    get_product_purchase_recommendations above.
    """
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    rows = (
        await db.execute(
            select(ProductDemandSignal, Trend.name)
            .outerjoin(Trend, Trend.id == ProductDemandSignal.trend_id)
            .where(ProductDemandSignal.product_id == product_id)
            .order_by(ProductDemandSignal.computed_at.desc())
        )
    ).all()
    return [_to_demand_signal_response(row, name) for row, name in rows]


@router.patch("/{product_id}", response_model=ProductResponse)
async def update_product(
    product_id: uuid.UUID,
    payload: ProductUpdateRequest,
    # §34: "Upload/edit product catalog" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    changes = payload.model_dump(exclude_unset=True)
    if product.status == WATCH_STATUS and changes.get("status") not in (None, WATCH_STATUS):
        # A market idea becoming a catalogue product counts toward the plan's product limit, like adding one.
        await require_product_room(db, await db.get(Organization, current_user.organization_id))
    if "search_phrase" in changes:
        product.attributes = with_client_phrase(product.attributes, changes.pop("search_phrase"))
    for field, value in changes.items():
        setattr(product, field, value)
    if changes.get("sku"):
        await db.flush()
        await link_unmatched_sales(db, current_user.organization_id)
    await db.commit()
    # §16 "Update triggers: ... product re-categorized" — category is the
    # field the graph groups by, but any edit is cheap enough to just
    # always rebuild rather than diffing which field actually changed.
    _trigger_client_graph_rebuild(current_user.organization_id)
    # No db.refresh() — see create_product() above.
    return ProductResponse.model_validate(product)


class CatalogDeleted(BaseModel):
    deleted: int


@router.delete("", response_model=CatalogDeleted)
async def delete_catalog(
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> CatalogDeleted:
    """Deletes every product in the client's catalogue (RLS: only its own), with each product's derived data (migration 0081); its
    market ideas and uploaded sales rows are kept. The page asks the client to confirm first."""
    result = await db.execute(delete(Product).where(Product.status != WATCH_STATUS))
    await db.commit()
    _trigger_client_graph_rebuild(current_user.organization_id)
    return CatalogDeleted(deleted=result.rowcount or 0)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(
    product_id: uuid.UUID,
    # §34: "Upload/edit product catalog" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> None:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    await db.delete(product)
    await db.commit()
    # §16 "Update triggers: ... product removed".
    _trigger_client_graph_rebuild(current_user.organization_id)


class MarketTrendResponse(BaseModel):
    keyword: str  # what was looked up on Google Trends
    status: str  # ok | no_data | failed
    score: float | None  # 0-100, 50 = flat
    direction: str | None  # rising | steady | falling
    source: str | None
    metrics: dict | None
    series: list | None  # [[iso date, interest 0-100], ...] weekly
    fetched_at: datetime


@router.get("/{product_id}/market-trend", response_model=MarketTrendResponse | None)
async def get_product_market_trend(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MarketTrendResponse | None:
    """The product's Google Trends reading (weekly, from the forecasting engine),
    or null when it hasn't been fetched yet."""
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    keyword = search_keyword(product)
    reading = await db.scalar(select(KeywordMarketTrend).where(KeywordMarketTrend.keyword == keyword)) if keyword else None
    if reading is None:
        return None
    return MarketTrendResponse(
        keyword=reading.keyword, status=reading.status,
        score=float(reading.score) if reading.score is not None else None,
        direction=reading.direction, source=reading.source, metrics=reading.metrics,
        series=reading.series, fetched_at=reading.fetched_at,
    )



class LiveListing(BaseModel):
    marketplace: str
    rank: int
    title: str
    brand: str | None
    price: float
    mrp: float | None
    currency: str
    rating: float | None
    rating_count: int | None
    in_stock: bool | None
    url: str
    image_url: str | None

    class Config:
        from_attributes = True


class LiveDataResponse(BaseModel):
    phrase: str | None
    market: str
    status: str  # collecting | ready | failed | none
    captured_on: date | None
    job_status: str | None
    job_error: str | None
    listings: list[LiveListing]


@router.get("/{product_id}/live-data", response_model=LiveDataResponse)
async def get_product_live_data(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LiveDataResponse:
    """The product's phrase on its market's marketplaces (app/scrape_jobs.py): the product page polls it while a live read runs."""
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    data = await live_data(db, product)
    job = data["job"]
    return LiveDataResponse(
        phrase=data["phrase"], market=data["market"], status=data["status"], captured_on=data["captured_on"],
        job_status=job.status if job else None, job_error=job.error if job else None,
        listings=[LiveListing.model_validate(row) for row in data["listings"]],
    )
