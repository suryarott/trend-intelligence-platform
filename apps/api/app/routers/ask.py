"""Ask (docs/RAG_PLAN.md). Phase 2: GET /ask/search, the knowledge index searched by meaning and words (app/ask_search.py), with
a link to each source. No model call; the query is embedded locally."""

import asyncio
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.ask_search import search
from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.llm import get_embedding_client
from app.rate_limit import limiter

router = APIRouter(prefix="/ask", tags=["ask"])


class SearchResult(BaseModel):
    id: uuid.UUID
    source_type: str  # trend | news | bestseller | product
    title: str
    snippet: str
    url: str | None  # an app path (/trends/..., /products/...) or the article's own address; none for a best-seller list
    published_at: datetime | None
    score: float
    similarity: float


@router.get("/search", response_model=list[SearchResult])
@limiter.limit("30/minute")  # each query costs ~150 ms of CPU to embed
async def ask_search(
    request: Request,
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(8, ge=1, le=20),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SearchResult]:
    query = q.strip()
    if len(query) < 2:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Type at least 2 characters")
    embedder = await asyncio.to_thread(get_embedding_client)  # the first call loads the model (1-7 s): off the event loop
    rows = await search(db, query, await embedder.embed_query(query), limit)
    return [SearchResult(**row._mapping) for row in rows]
