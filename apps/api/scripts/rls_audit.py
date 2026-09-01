"""Sprint 10 — "RLS audit across every tenant table" (§37 Multi-tenancy:
"Row-level security on every tenant table... no cross-tenant data leakage
under any query path").

Unlike scripts/rls_smoke_test.py (which proves isolation actually holds
for two specific tables by attempting real cross-org reads/writes), this
script is a structural audit: it introspects the LIVE database's
pg_catalog directly and checks every single table SQLAlchemy knows about
— not a hand-maintained list that could silently drift out of date as
new tables get added sprint over sprint. A table is expected to be
RLS-protected if and only if it has an `organization_id` column (the
established convention throughout this codebase — see app/models.py's
module docstring on every sprint's RLS/no-RLS reasoning); `organizations`
and `roles` themselves are the two explicit exceptions (root/reference
tables with no tenant column to filter by).

Run inside the compose stack:

    docker compose exec api python -m scripts.rls_audit
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.db import fresh_worker_session
from app.models import Base

# Tables that intentionally have no organization_id and are NOT expected
# to carry RLS — every other table in Base.metadata is checked against
# whether it actually has that column, not against a hardcoded list, so
# this script can't silently drift the way a hand-maintained allowlist
# could.
NO_ORG_COLUMN_EXPECTED = {"organizations", "roles"}

# The inverse, rare case: a table that DOES have organization_id (so the
# generic "has the column -> must have RLS" heuristic above would flag it)
# but is deliberately not RLS-protected. Exactly one table so far —
# audit_logs (migration 0015): organization_id is nullable (not every
# admin action is org-scoped) and nothing client-facing ever reads this
# table, only the admin-only GET /admin/audit-logs — see that migration's
# own docstring for the full reasoning. Caught by this exact audit script
# the first time it ran after 0015 landed, which is the point of it
# existing: an exception has to be named explicitly here, not silently
# skipped.
ORG_COLUMN_BUT_NO_RLS_EXPECTED = {"audit_logs"}


async def main() -> None:
    expected_tenant_tables = set()
    expected_platform_tables = set()
    for table in Base.metadata.sorted_tables:
        has_org_column = "organization_id" in table.columns
        if has_org_column and table.name not in ORG_COLUMN_BUT_NO_RLS_EXPECTED:
            expected_tenant_tables.add(table.name)
        else:
            expected_platform_tables.add(table.name)

    async with fresh_worker_session() as db:
        rows = (
            await db.execute(
                text(
                    """
                    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                           EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid) AS has_policy
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind = 'r' AND n.nspname = 'public'
                    """
                )
            )
        ).all()

    live_tables = {r.relname: r for r in rows}

    failures: list[str] = []

    # Every table SQLAlchemy knows about must actually exist in the DB —
    # catches a model that was added but never migrated.
    for name in expected_tenant_tables | expected_platform_tables:
        if name not in live_tables:
            failures.append(f"'{name}' is declared in app/models.py but does not exist in the live database")

    for name in expected_tenant_tables:
        row = live_tables.get(name)
        if row is None:
            continue
        if not row.relrowsecurity:
            failures.append(f"'{name}' has organization_id but RLS is NOT enabled (relrowsecurity=false)")
        if not row.relforcerowsecurity:
            failures.append(
                f"'{name}' has organization_id but RLS is not FORCED (relforcerowsecurity=false) — "
                "the table owner (migrations run as postgres) would silently bypass it"
            )
        if not row.has_policy:
            failures.append(f"'{name}' has RLS enabled but no policy exists — every row would be invisible, not protected")
        status = "OK" if not any(f.startswith(f"'{name}'") for f in failures) else "FAIL"
        print(f"{status}: {name} (tenant) — rowsecurity={row.relrowsecurity}, forced={row.relforcerowsecurity}, policy={row.has_policy}")

    for name in expected_platform_tables:
        if name in NO_ORG_COLUMN_EXPECTED:
            continue
        row = live_tables.get(name)
        if row is None:
            continue
        if row.relrowsecurity:
            failures.append(
                f"'{name}' has no organization_id column but RLS IS enabled — either it's missing the "
                "column it should have, or this script's platform-wide classification is stale"
            )
        print(f"OK: {name} (platform-wide, no organization_id) — rowsecurity={row.relrowsecurity}")

    print(f"\nAudited {len(expected_tenant_tables)} tenant table(s), {len(expected_platform_tables)} platform-wide table(s).")

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(f"  - {f}")
        raise SystemExit(1)

    print("\nAll tenant tables carry RLS + FORCE RLS + at least one policy; no platform-wide table has RLS enabled.")


if __name__ == "__main__":
    asyncio.run(main())
