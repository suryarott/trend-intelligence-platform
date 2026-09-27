"""§9/§10 Catalog — manual product CRUD plus CSV bulk upload.

LLM attribute extraction (category + tags) runs inline for a manual
create and inside the Celery worker (app/tasks/catalog.py) for CSV rows.
Both call sites treat extraction failure as non-fatal — a bad Anthropic
call must not block adding the product itself, only leave category/tags
empty (see each try/except below and the worker task's docstring).
"""

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.catalog_fields import clean_image_url, clean_sku
from app.db import get_db
from app.llm import get_llm_client
from app.models import (
    CatalogUpload,
    Opportunity,
    Product,
    ProductDemandSignal,
    ProductInventory,
    PurchaseRecommendation,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
)
from app.tasks.catalog import parse_catalog_csv
from app.tasks.sales import link_unmatched_sales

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

    class Config:
        from_attributes = True


class ProductCreateRequest(BaseModel):
    name: str
    description: str | None = None
    sku: str | None = None
    image_url: str | None = None

    @field_validator("sku")
    @classmethod
    def _sku(cls, v):
        return clean_sku(v)

    @field_validator("image_url")
    @classmethod
    def _image_url(cls, v):
        return clean_image_url(v)


class ProductUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    status: str | None = None
    sku: str | None = None
    image_url: str | None = None

    @field_validator("sku")
    @classmethod
    def _sku(cls, v):
        return clean_sku(v)

    @field_validator("image_url")
    @classmethod
    def _image_url(cls, v):
        return clean_image_url(v)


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
    total = (await db.execute(select(func.count()).select_from(Product))).scalar_one()
    response.headers["X-Total-Count"] = str(total)
    result = await db.execute(
        select(Product).order_by(Product.created_at.desc()).offset(offset).limit(limit)
    )
    return [ProductResponse.model_validate(p) for p in result.scalars().all()]


@router.post("", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreateRequest,
    # §34: "Upload/edit product catalog" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    product = Product(
        organization_id=current_user.organization_id,
        name=payload.name,
        description=payload.description,
        sku=payload.sku,
        image_url=payload.image_url,
        source="manual",
    )
    if payload.description:
        await _extract_attributes_best_effort(product, f"{payload.name}\n\n{payload.description}")
    db.add(product)
    await db.flush()
    if product.sku:
        # Sales uploaded before this SKU existed get attached to it now.
        await link_unmatched_sales(db, current_user.organization_id)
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

    raw = await file.read()
    try:
        csv_text = raw.decode("utf-8-sig")  # -sig strips the BOM Excel sometimes adds
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"CSV must be UTF-8 encoded: {exc}"
        ) from exc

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
        setattr(inventory, field, value)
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
