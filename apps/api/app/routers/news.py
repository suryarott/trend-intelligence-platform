"""News — e-commerce headlines from publishers' RSS feeds (migration 0053, collected by
apps/ingestion-engine), for the clients' News page.

The articles are the same for every client. What differs is how each one relates to the
client, worked out here when the page is read so nothing is stored per client:
  mentions            the client's product phrases found in the headline or excerpt
  matched_categories  the article's categories (tagged by app/tasks/news.py) that the
                      client sells in
  for_you             either of the above
"""

import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.market_trend import search_keyword
from app.models import NewsArticle, Product

router = APIRouter(prefix="/news", tags=["news"])

MAX_AGE_DAYS = 45
MAX_ARTICLES = 100


class NewsArticleOut(BaseModel):
    id: uuid.UUID
    source: str
    title: str
    url: str
    summary: str | None
    published_at: datetime
    categories: list[str]  # CATEGORY_TAXONOMY keys the article is about; empty when none or not tagged yet
    mentions: list[str]  # the client's product phrases found in the headline/excerpt
    matched_categories: list[str]  # the article's categories that the client has products in
    for_you: bool


def mentioned(text: str, keywords: list[str]) -> list[str]:
    """Whole-phrase, case-insensitive match; a plural 's' still matches ("dog bed" finds "dog beds").
    ponytail: plain text match, so a very generic phrase ("slide") can match unrelated news. Match
    by embedding similarity (the embedding client already exists) if that shows up in practice."""
    text = text.lower()
    return [k for k in keywords if re.search(rf"\b{re.escape(k)}s?\b", text)]


@router.get("", response_model=list[NewsArticleOut])
async def list_news(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[NewsArticleOut]:
    """The newest articles (last 45 days), each with the client's own products it mentions."""
    return await news_for_client(db)


async def news_for_client(db: AsyncSession) -> list[NewsArticleOut]:
    """The same list for any session with the tenant already set (the weekly digest uses it too)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    articles = (
        await db.execute(
            select(NewsArticle)
            .where(NewsArticle.published_at >= cutoff)
            .order_by(NewsArticle.published_at.desc())
            .limit(MAX_ARTICLES)
        )
    ).scalars().all()
    products = (await db.execute(select(Product).where(Product.status == "active"))).scalars().all()
    keywords = sorted({k for k in (search_keyword(p) for p in products) if k})
    sold_in = {p.category for p in products if p.category}
    out = []
    for a in articles:
        mentions = mentioned(f"{a.title} {a.summary or ''}", keywords)
        matched = [c for c in a.categories or [] if c in sold_in]
        out.append(
            NewsArticleOut(
                id=a.id, source=a.source, title=a.title, url=a.url, summary=a.summary, published_at=a.published_at,
                categories=a.categories or [], mentions=mentions, matched_categories=matched,
                for_you=bool(mentions or matched),
            )
        )
    return out
