"""app/job_runs.py: which collector runs get a Monitoring row, and that
the row is written under the real app_ingestion role (INSERT-only,
migration 0042)."""

import asyncio
import os
import uuid

import asyncpg
import pytest

from app.config import settings
from app.job_runs import DISABLED_IN_ADMIN_REASON, SWITCHED_OFF_IN_ADMIN_REASON, _outcome, track_run

ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


@pytest.mark.parametrize(
    "result, expected",
    [
        # silent: nothing to show
        ({"skipped_disabled": True}, (False, None)),
        ({"skipped_disabled": True, "reason": DISABLED_IN_ADMIN_REASON}, (False, None)),
        ({"reddit": {"skipped_disabled": True, "reason": DISABLED_IN_ADMIN_REASON}}, (False, None)),
        # a paid collector switched off in Admin on purpose (India's Meta ads, 2026-12): silent too, not a daily failure
        ({"skipped_disabled": True, "reason": SWITCHED_OFF_IN_ADMIN_REASON}, (False, None)),
        # enabled but can't run: the case that used to be invisible
        ({"skipped_disabled": True, "reason": "YOUTUBE_API_KEY is not set"}, (True, "YOUTUBE_API_KEY is not set")),
        # every request failed vs. some worked vs. nothing new
        ({"inserted": 0, "failed": ["403 Forbidden"]}, (True, "403 Forbidden")),
        ({"inserted_signals": 0, "inserted_products": 0, "failed_terms": ["a", "b"]}, (True, "a; b")),
        ({"inserted": 2, "failed": ["one term"]}, (True, None)),
        ({"inserted": 0, "failed": []}, (True, None)),
        # Apify: {platform: {...}}, one platform worked
        ({"x": {"inserted": 0, "failed": ["limit"]}, "tiktok": {"inserted": 5, "failed": []}, "total_cost_usd": 0.1}, (True, None)),
        ({"x": {"inserted": 0, "failed": ["limit"]}, "total_cost_usd": 0.0}, (True, "limit")),
        # a whole platform broken fails the run even when another platform inserted rows (Instagram counters, 2026-12-07)
        ({"inserted_counters": 9, "failed": [], "broken": ["instagram: none of the 9 hashtags"]}, (True, "instagram: none of the 9 hashtags")),
    ],
)
def test_outcome(result, expected):
    assert _outcome(result) == expected


@pytest.mark.skipif(not ADMIN_DSN, reason="TEST_ADMIN_DATABASE_URL not set — DB tests skipped")
def test_track_run_writes_rows_as_app_ingestion():
    assert ADMIN_DSN.rsplit("/", 1)[-1].endswith(("_ci", "_test")) and settings.database_url.rsplit("/", 1)[-1].endswith(("_ci", "_test"))
    tag = uuid.uuid4().hex[:8]
    ok, missing, quiet, boom = (f"collect_test_{tag}_{n}" for n in ("ok", "missing", "quiet", "boom"))

    async def work(result):
        return result

    async def explode():
        raise RuntimeError("boom")

    async def go():
        await track_run(ok, work({"inserted": 3, "failed": []}))
        await track_run(missing, work({"skipped_disabled": True, "reason": "no key"}))
        await track_run(quiet, work({"skipped_disabled": True}))
        with pytest.raises(RuntimeError):
            await track_run(boom, explode())

    async def read():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            rows = await conn.fetch("SELECT job_name, status, error_message, result_json IS NOT NULL AS has_result FROM job_runs WHERE job_name LIKE $1", f"collect_test_{tag}_%")
            await conn.execute("DELETE FROM job_runs WHERE job_name LIKE $1", f"collect_test_{tag}_%")
            return {r["job_name"]: r for r in rows}
        finally:
            await conn.close()

    asyncio.run(go())
    rows = asyncio.run(read())

    assert set(rows) == {ok, missing, boom}  # the plain skip wrote nothing
    assert (rows[ok]["status"], rows[ok]["has_result"]) == ("ok", True)
    assert (rows[missing]["status"], rows[missing]["error_message"]) == ("failed", "no key")
    assert rows[boom]["status"] == "failed" and "RuntimeError: boom" in rows[boom]["error_message"]
