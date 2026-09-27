"""Deliberately thin — Core table definitions mirroring apps/api's
migration 0017 exactly, not the main app's full ORM. This service only
ever does one thing to the database: INSERT into these two tables (the
app_ingestion role, created by that same migration, can't do anything
else). Pulling in apps/api's SQLAlchemy models would mean importing a
whole other app's ORM (tenant tables, RLS-aware session helpers, none of
which apply here) just to reach two tables — a real coupling cost for no
real benefit, when this service and apps/api already agree on the schema
through the migration itself as the single source of truth.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Column, Integer, MetaData, Numeric, String, Table, Text, TIMESTAMP, func
from sqlalchemy.dialects.postgresql import UUID, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings

metadata = MetaData()

staged_raw_signals = Table(
    "staged_raw_signals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("source", String, nullable=False),
    Column("external_id", String, nullable=True),
    Column("raw_text", Text, nullable=False),
    Column("engagement", Integer, nullable=True),
    Column("scraped_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("processed_at", TIMESTAMP(timezone=True), nullable=True),
)

staged_products = Table(
    "staged_products",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("source", String, nullable=False),
    Column("external_id", String, nullable=True),
    Column("name", String, nullable=False),
    Column("description", Text, nullable=True),
    Column("price", Numeric(10, 2), nullable=True),
    Column("currency", String, nullable=True),
    Column("category", String, nullable=True),
    Column("product_url", String, nullable=True),
    Column("image_url", String, nullable=True),
    Column("scraped_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("processed_at", TIMESTAMP(timezone=True), nullable=True),
)

# NullPool: every Celery task body runs under its own asyncio.run(), i.e. a
# brand-new event loop per task. A pooled asyncpg connection is bound to the
# loop that opened it, so reusing one in the next task raised "attached to
# a different loop" / "Event loop is closed" — seen live on run_scrape, and
# the same code path saves every paid Apify pull. With NullPool each
# session opens its own connection in the current loop and closes it at
# the end; a handful of inserts per task makes the pooling loss irrelevant.
# (apps/api solves the same problem with fresh_worker_session(); app/quota.py
# here does the same for Redis.)
_engine = create_async_engine(settings.database_url, poolclass=NullPool)
_session_factory = async_sessionmaker(_engine, expire_on_commit=False)


def session() -> AsyncSession:
    return _session_factory()


async def insert_raw_signals(rows: list[dict]) -> int:
    """rows: [{source, external_id, raw_text, engagement}]. Idempotent —
    mirrors raw_signals' own partial unique index (migration 0017), so
    re-running a scrape/pull only ever adds genuinely new items. Returns
    the number of rows actually inserted."""
    if not rows:
        return 0
    async with session() as db:
        stmt = (
            pg_insert(staged_raw_signals)
            .values([{**r, "id": uuid.uuid4()} for r in rows])
            .on_conflict_do_nothing(
                index_elements=["source", "external_id"],
                index_where=staged_raw_signals.c.external_id.is_not(None),
            )
            .returning(staged_raw_signals.c.id)
        )
        inserted = len((await db.execute(stmt)).all())
        await db.commit()
    # Rows skipped as duplicates are NOT counted — this used to return
    # len(rows), so a re-pull of the same posts reported them as new.
    return inserted


async def insert_products(rows: list[dict]) -> int:
    """rows: [{source, external_id, name, description, price, currency,
    category, product_url, image_url}]."""
    if not rows:
        return 0
    async with session() as db:
        stmt = (
            pg_insert(staged_products)
            .values([{**r, "id": uuid.uuid4()} for r in rows])
            .on_conflict_do_nothing(
                index_elements=["source", "external_id"],
                index_where=staged_products.c.external_id.is_not(None),
            )
            .returning(staged_products.c.id)
        )
        inserted = len((await db.execute(stmt)).all())
        await db.commit()
    # Rows skipped as duplicates are NOT counted — this used to return
    # len(rows), so a re-pull of the same posts reported them as new.
    return inserted
