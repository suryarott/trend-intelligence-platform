"""Ask (docs/RAG_PLAN.md).

GET /ask/search: the knowledge index searched by meaning and words (app/ask_search.py), with a link to each source. No model call.
POST /ask: a short answer whose every sentence cites those sources (app/ask_answer.py). At most one model call, within a daily cap
per organisation. POST /ask/{id}/feedback: the client's thumbs up or down on one of their answers."""

import asyncio
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ask_answer import ask
from app.ask_search import search
from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.llm import get_embedding_client
from app.models import AskLog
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


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=300)


class AskSource(BaseModel):
    number: int  # what the answer's sentences cite
    id: uuid.UUID
    source_type: str
    title: str
    snippet: str
    url: str | None
    published_at: datetime | None
    similarity: float


class AskSentence(BaseModel):
    text: str
    sources: list[int]


class AskResponse(BaseModel):
    id: uuid.UUID  # for POST /ask/{id}/feedback
    status: str  # answered | no_answer | not_enough_data | limit_reached | unavailable
    answer: list[AskSentence]  # empty unless answered
    sources: list[AskSource]
    asks_left: int  # answers left for the organisation today


@router.post("", response_model=AskResponse)
@limiter.limit("10/minute")
async def ask_question(
    request: Request,
    payload: AskRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AskResponse:
    question = " ".join(payload.question.split())
    if len(question) < 3:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Type at least 3 characters")
    result = await ask(db, question, current_user.organization_id, current_user.user_id)
    await db.commit()
    return AskResponse.model_validate(result, from_attributes=True)


class AskFeedback(BaseModel):
    helpful: bool


@router.post("/{ask_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def ask_feedback(
    ask_id: uuid.UUID,
    payload: AskFeedback,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Thumbs up or down on one of the organisation's own answers (RLS hides everyone else's: 404)."""
    rated = await db.execute(update(AskLog).where(AskLog.id == ask_id, AskLog.organization_id == current_user.organization_id)
                             .values(helpful=payload.helpful))
    if rated.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such question")
    await db.commit()
