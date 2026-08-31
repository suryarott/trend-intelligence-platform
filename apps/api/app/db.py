import uuid
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(settings.database_url, echo=False)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


# Sprint 9 — a separate engine bound to the app_admin role (NOSUPERUSER,
# BYPASSRLS, SELECT-only — migration 0013), used ONLY by the handful of
# admin routes that need a genuinely cross-tenant read (see
# app/models.py's module docstring). Never import this into a route that
# hasn't already gated itself with require_role("super_admin",
# "platform_admin") — get_admin_db() itself does no role checking, same as
# get_db() doesn't; the route's own dependency order is what makes this safe.
admin_engine = create_async_engine(settings.database_url_platform_admin, echo=False)
# autoflush=False, belt-and-suspenders alongside the DB-level SELECT-only
# grant: some read helper this session gets passed into (e.g.
# app/tasks/relevance.py's _audience_overlap_input, which opportunistically
# caches an inferred embedding onto the Trend object it's given) could mark
# an ORM object dirty; without autoflush, that dirty state is simply
# discarded when the session closes rather than triggering an UPDATE that
# app_admin has no privilege to run.
AsyncAdminSessionLocal = async_sessionmaker(admin_engine, expire_on_commit=False, autoflush=False)


async def get_admin_db():
    async with AsyncAdminSessionLocal() as session:
        yield session


@asynccontextmanager
async def fresh_worker_session():
    """A DB session backed by its own engine — never the module-level
    `engine`/`AsyncSessionLocal` above. Use this inside every Celery task
    body, not get_db()/AsyncSessionLocal.

    Why: asyncpg's connection pool binds to whichever event loop first
    touches it, but a Celery task's sync entrypoint wraps its async body in
    `asyncio.run()`, which spins up a brand-new loop on every single
    invocation. Reuse the shared engine across two invocations in the same
    long-lived worker process and the second one raises "Future attached
    to a different loop" — hit for real the first time this flow got two
    uploads through one worker process (see git history on
    app/tasks/catalog.py). A fresh engine per invocation, disposed at the
    end, sidesteps this entirely; the extra pool spin-up per task doesn't
    matter at the volumes these jobs run at.
    """
    task_engine = create_async_engine(settings.database_url, echo=False)
    session_factory = async_sessionmaker(task_engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            yield session
    finally:
        await task_engine.dispose()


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


async def set_current_identity(session: AsyncSession, external_auth_id: str) -> None:
    """Scope this transaction to let a user look up their OWN `users` row
    before their organization_id is known — the login/signup bootstrap
    problem: you can't SET app.current_org to an org you don't know yet.

    Paired with the second USING clause on the `users` RLS policy (see
    migrations/versions/0002_users_self_lookup.py): a row is visible if it's
    in your current org, OR its external_auth_id matches this value. Safe
    specifically because external_auth_id always comes from a verified
    token claim (Clerk JWKS or the local dev-token path) after signature
    checking — never raw client input — so this can only ever resolve one
    row: the caller's own. WITH CHECK on writes stays org-only, so this
    can't be used to write into another tenant's rows either.
    """
    # Same bind-parameter limitation as set_tenant() above — SET LOCAL can't
    # take a protocol-level param. Defensive quote-escaping since, unlike
    # organization_id, this isn't constrained to UUID shape.
    safe_id = external_auth_id.replace("'", "''")
    await session.execute(text(f"SET LOCAL app.current_external_auth_id = '{safe_id}'"))
