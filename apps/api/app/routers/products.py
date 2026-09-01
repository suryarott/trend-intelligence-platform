"""§9/§10 Catalog — manual product CRUD plus CSV bulk upload.

LLM attribute extraction (category + tags) runs inline for a manual
create and inside the Celery worker (app/tasks/catalog.py) for CSV rows.
Both call sites treat extraction failure as non-fatal — a bad Anthropic
call must not block adding the product itself, only leave category/tags
empty (see each try/except below and the worker task's docstring).
"""

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.llm import get_llm_client
from app.models import CatalogUpload, Opportunity, Product, Trend, TrendProductMapping, TrendRelevanceScore
from app.tasks.catalog import parse_catalog_csv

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

    class Config:
        from_attributes = True


class ProductCreateRequest(BaseModel):
    name: str
    description: str | None = None


class ProductUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    status: str | None = None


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
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ProductResponse]:
    # RLS already scopes this to current_user's org with no explicit WHERE —
    # the belt-and-suspenders check that write paths need isn't relevant to
    # a plain SELECT.
    result = await db.execute(select(Product).order_by(Product.created_at.desc()))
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
        source="manual",
    )
    if payload.description:
        await _extract_attributes_best_effort(product, f"{payload.name}\n\n{payload.description}")
    db.add(product)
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
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(product, field, value)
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
