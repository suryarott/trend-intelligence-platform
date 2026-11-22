"""GET /products/{id}/marketplace-momentum: how the product's Amazon listing moved on the charts and in keyword search lately
(app/marketplace_momentum.py). Any signed-in user of the product's organization; the product is read under RLS."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.marketplace_momentum import MarketplaceMomentum, product_momentum
from app.models import Product

router = APIRouter(prefix="/products", tags=["products"])


@router.get("/{product_id}/marketplace-momentum", response_model=MarketplaceMomentum)
async def get_marketplace_momentum(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MarketplaceMomentum:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    return await product_momentum(db, product)
