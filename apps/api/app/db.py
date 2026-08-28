import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(settings.database_url, echo=False)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


async def set_tenant(session: AsyncSession, organization_id: str) -> None:
    """Scope the current transaction to one org for RLS (BR-009).

    Call once per request after auth resolves organization_id from the
    verified token, before any tenant-scoped query runs. `SET LOCAL` keeps
    the setting inside the current transaction only — it never leaks across
    pooled connections to a different request.

    Postgres's `SET`/`SET LOCAL` don't accept protocol-level bind parameters,
    so the value has to be inlined rather than passed as a param — the
    uuid.UUID() parse below is what makes that safe: it raises before any
    string reaches the database unless it's already a well-formed UUID.
    """
    org_uuid = organization_id if isinstance(organization_id, uuid.UUID) else uuid.UUID(str(organization_id))
    await session.execute(text(f"SET LOCAL app.current_org = '{org_uuid}'"))
