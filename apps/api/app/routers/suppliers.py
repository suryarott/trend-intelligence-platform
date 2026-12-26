"""Supplier offers for the client's own product phrases, and the followed social accounts (app/supplier_offers.py)."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.config import settings
from app.db import get_db
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import Product
from app.supplier_offers import SocialAccount, SupplierOffer, social_accounts, supplier_offers

router = APIRouter(tags=["suppliers"])


class PhraseOffers(BaseModel):
    phrase: str
    offers: list[SupplierOffer]


class SuppliersOut(BaseModel):
    tracked: int  # the client's phrases looked at, including those with no offers
    phrases: list[PhraseOffers]


@router.get("/supplier-offers", response_model=SuppliersOut)
async def offers(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> SuppliersOut:
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    phrases = {p.lower() for p in map(search_keyword, products) if p}  # the scraper searches phrases in lower case
    found = await supplier_offers(db, phrases, settings.market, datetime.now(timezone.utc).date())
    return SuppliersOut(tracked=len(phrases), phrases=[PhraseOffers(phrase=p, offers=found[p]) for p in sorted(found)])


@router.get("/social-accounts", response_model=list[SocialAccount])
async def accounts(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[SocialAccount]:
    return await social_accounts(db, datetime.now(timezone.utc).date())
